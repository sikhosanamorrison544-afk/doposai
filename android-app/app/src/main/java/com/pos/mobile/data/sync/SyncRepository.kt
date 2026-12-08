package com.pos.mobile.data.sync

import android.content.Context
import android.util.Log
import org.json.JSONObject
import com.pos.mobile.data.local.dao.*
import com.pos.mobile.data.local.entity.*
import com.pos.mobile.data.remote.ApiService
import com.pos.mobile.data.remote.SaleCreateDto
import com.pos.mobile.data.remote.SaleItemInputDto
import com.pos.mobile.data.remote.PaymentInputDto
import com.pos.mobile.sync.FailedSaleReconciliation
import com.pos.mobile.sync.MasterSyncEndpoints
import com.pos.mobile.sync.MasterSyncResult
import com.pos.mobile.sync.OfflineCacheKeys
import com.pos.mobile.sync.SaleSyncLog
import com.pos.mobile.sync.SyncPolicy
import androidx.room.withTransaction
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.UUID

/**
 * Single source of truth: UI always reads from local DB.
 * This repository handles:
 * - Pull: fetch products/customers from API and write to local DB, update last_synced_at.
 * - Push: read unsynced sales from sync_queue, POST to API, mark synced and update last_synced_at.
 */
class SyncRepository(
    private val api: ApiService,
    private val productDao: ProductDao,
    private val categoryDao: CategoryDao,
    private val customerDao: CustomerDao,
    private val saleDao: SaleDao,
    private val saleItemDao: SaleItemDao,
    private val paymentDao: PaymentDao,
    private val syncQueueDao: SyncQueueDao,
    private val syncMetadataDao: SyncMetadataDao,
    private val apiCacheDao: ApiCacheDao,
    private val offlineMutationDao: OfflineMutationDao,
    private val supplierDao: SupplierDao,
    private val branchDao: BranchDao,
    private val enterpriseCacheDao: EnterpriseCacheDao,
    private val baseUrl: String,
    private val database: com.pos.mobile.data.local.AppDatabase? = null,
) {
    companion object {
        private const val TAG = "SyncRepository"
        private const val PAGE_SIZE = 500
        private const val MAX_LIST_ROWS = 20_000
    }

    private suspend fun fetchAllProducts(auth: String): Result<List<com.pos.mobile.data.remote.ProductDto>> {
        val all = mutableListOf<com.pos.mobile.data.remote.ProductDto>()
        var offset = 0
        while (offset < MAX_LIST_ROWS) {
            val res = api.getProducts(auth, limit = PAGE_SIZE, offset = offset)
            if (!res.isSuccessful) {
                return Result.failure(Exception(res.errorBody()?.string() ?: "HTTP ${res.code()}"))
            }
            val batch = res.body() ?: emptyList()
            if (batch.isEmpty()) break
            all.addAll(batch)
            offset += batch.size
            if (batch.size < PAGE_SIZE) break
        }
        return Result.success(all)
    }

    private suspend fun fetchAllCustomers(auth: String): Result<List<com.pos.mobile.data.remote.CustomerDto>> {
        val all = mutableListOf<com.pos.mobile.data.remote.CustomerDto>()
        var offset = 0
        while (offset < MAX_LIST_ROWS) {
            val res = api.getCustomers(auth, limit = PAGE_SIZE, offset = offset)
            if (!res.isSuccessful) {
                return Result.failure(Exception(res.errorBody()?.string() ?: "HTTP ${res.code()}"))
            }
            val batch = res.body() ?: emptyList()
            if (batch.isEmpty()) break
            all.addAll(batch)
            offset += batch.size
            if (batch.size < PAGE_SIZE) break
        }
        return Result.success(all)
    }

    suspend fun pullProductsAndCustomers(token: String): Result<Unit> = withContext(Dispatchers.IO) {
        try {
            // Never replace local catalog while sales still need upload — that
            // restores pre-sale stock and makes deductions look "undone".
            val openUploads = syncQueueDao.countOpenUploads()
            if (openUploads > 0) {
                Log.w(
                    TAG,
                    "Defer catalog pull — $openUploads sale(s) still pending/syncing",
                )
                return@withContext Result.failure(
                    Exception("Catalog pull deferred: $openUploads sale upload(s) open"),
                )
            }
            val now = System.currentTimeMillis()
            val auth = "Bearer $token"
            val productsResult = fetchAllProducts(auth)
            if (productsResult.isFailure) {
                val err = productsResult.exceptionOrNull()?.message ?: "Product sync failed"
                syncMetadataDao.insert(
                    SyncMetadataEntity(
                        key = SyncMetadataEntity.KEY_PRODUCTS,
                        lastSyncedAt = now,
                        lastSyncSuccess = false
                    )
                )
                return@withContext Result.failure(Exception(err))
            }
            val list = productsResult.getOrThrow()
            val entities = list.map { p ->
                ProductEntity(
                    id = p.id,
                    name = p.name,
                    barcode = p.barcode,
                    categoryId = p.category_id,
                    stockQty = p.stock_qty,
                    reservedQty = p.reserved_qty,
                    sellingPrice = p.selling_price,
                    costPrice = p.cost_price,
                    isActive = p.is_active,
                    serverSyncedAt = now,
                )
            }
            productDao.deleteAll()
            if (entities.isNotEmpty()) {
                productDao.insertAll(entities)
            }
            syncMetadataDao.insert(
                SyncMetadataEntity(
                    key = SyncMetadataEntity.KEY_PRODUCTS,
                    lastSyncedAt = now,
                    lastSyncSuccess = true
                )
            )

            val customersResult = fetchAllCustomers(auth)
            if (customersResult.isSuccess) {
                val customers = customersResult.getOrThrow()
                customerDao.deleteAll()
                if (customers.isNotEmpty()) {
                    val customerEntities = customers.map { c ->
                        CustomerEntity(
                            id = c.id,
                            name = c.name,
                            phone = c.phone,
                            email = c.email,
                            serverSyncedAt = now
                        )
                    }
                    customerDao.insertAll(customerEntities)
                }
                syncMetadataDao.insert(
                    SyncMetadataEntity(
                        key = SyncMetadataEntity.KEY_CUSTOMERS,
                        lastSyncedAt = now,
                        lastSyncSuccess = true
                    )
                )
            }
            Result.success(Unit)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /** Cache store name, address, and phone for receipt printing. */
    suspend fun persistStoreSettings(context: Context, token: String) = withContext(Dispatchers.IO) {
        try {
            val url = baseUrl.trimEnd('/') + "/api/store-settings"
            val res = api.getUrl(url, "Bearer $token")
            if (!res.isSuccessful) return@withContext
            val body = res.body()?.string() ?: return@withContext
            val o = JSONObject(body)
            context.getSharedPreferences("pos", Context.MODE_PRIVATE).edit()
                .putString("store_name", o.optString("store_name", "All In One POS"))
                .putString("store_phone", o.optString("store_phone", ""))
                .putString("store_location", o.optString("store_location", ""))
                .putString("store_settings_json", body)
                .apply()
        } catch (e: Exception) {
            Log.w(TAG, "persistStoreSettings failed", e)
        }
    }

    data class PushDrainResult(
        val pushed: Int,
        val remaining: Int,
        val oldestPendingAgeMs: Long,
        val hadRetryableFailures: Boolean,
    )

    /**
     * Push one unsynced sale to the API. Called by SyncWorker for each pending row in sync_queue.
     */
    suspend fun pushSale(token: String, queueItem: SyncQueueEntity): Result<Int> = withContext(Dispatchers.IO) {
        try {
            val sale = saleDao.getByLocalId(queueItem.saleLocalId) ?: run {
                syncQueueDao.updateStatus(queueItem.id, SyncQueueEntity.STATUS_FAILED, "Sale not found")
                return@withContext Result.failure(Exception("Sale not found"))
            }
            var clientUuid = queueItem.clientSaleUuid
            if (clientUuid.isNullOrBlank()) {
                clientUuid = UUID.randomUUID().toString()
                syncQueueDao.setClientSaleUuid(queueItem.id, clientUuid)
            }
            val items = saleItemDao.getBySaleLocalId(queueItem.saleLocalId)
            val payments = paymentDao.getBySaleLocalId(queueItem.saleLocalId)
            val dto = SaleCreateDto(
                customer_id = sale.customerId,
                items = items.map { SaleItemInputDto(it.productId, it.quantity, it.unitPrice, it.discount) },
                payments = payments.map { PaymentInputDto(it.method, it.amount) },
                notes = sale.notes,
                collection_status = sale.collectionStatus,
                client_sale_id = clientUuid,
            )
            syncQueueDao.updateStatus(queueItem.id, SyncQueueEntity.STATUS_SYNCING, null)
            val attempt = queueItem.retryCount + 1
            SaleSyncLog.event(
                clientSaleId = clientUuid,
                queueId = queueItem.id,
                status = SyncQueueEntity.STATUS_SYNCING,
                attempt = attempt,
                endpoint = "/api/sales",
                action = "post",
            )
            val response = api.createSale("Bearer $token", dto)
            if (!response.isSuccessful) {
                val code = response.code()
                val err = (response.errorBody()?.string() ?: "HTTP $code").take(500)
                // Auth failures keep the sale queued forever until refresh/re-login.
                if (!SyncPolicy.isAuthHttp(code)) {
                    syncQueueDao.incrementRetryWithHttp(queueItem.id, err, code)
                } else {
                    syncQueueDao.updateStatusWithHttp(
                        queueItem.id,
                        SyncQueueEntity.STATUS_PENDING,
                        err,
                        code,
                    )
                }
                val attempts = if (SyncPolicy.isAuthHttp(code)) queueItem.retryCount else queueItem.retryCount + 1
                val markFailed = SyncPolicy.shouldMarkFailed(code, attempts, err)
                if (markFailed) {
                    syncQueueDao.updateStatusWithHttp(
                        queueItem.id,
                        SyncQueueEntity.STATUS_FAILED,
                        err,
                        code,
                    )
                    SaleSyncLog.event(
                        clientSaleId = clientUuid,
                        queueId = queueItem.id,
                        status = SyncQueueEntity.STATUS_FAILED,
                        attempt = attempts,
                        endpoint = "/api/sales",
                        httpStatus = code,
                        result = "HTTP_$code",
                        action = "retain_failed",
                    )
                    // Confirmed unprocessed rejection → restore Room stock once; unblock catalog.
                    maybeReconcileFailedSale(
                        queueItem.copy(
                            status = SyncQueueEntity.STATUS_FAILED,
                            lastError = err,
                            lastHttpStatus = code,
                            retryCount = attempts,
                        ),
                    )
                } else {
                    syncQueueDao.updateStatusWithHttp(
                        queueItem.id,
                        SyncQueueEntity.STATUS_PENDING,
                        err,
                        code,
                    )
                    SaleSyncLog.event(
                        clientSaleId = clientUuid,
                        queueId = queueItem.id,
                        status = SyncQueueEntity.STATUS_PENDING,
                        attempt = attempts,
                        endpoint = "/api/sales",
                        httpStatus = code,
                        result = "HTTP_$code",
                        action = if (SyncPolicy.isAuthHttp(code)) "retry_auth" else "retry",
                    )
                }
                return@withContext Result.failure(Exception(err))
            }
            val serverId = response.body()!!.id
            val now = System.currentTimeMillis()
            saleDao.markSynced(queueItem.saleLocalId, serverId, now)
            syncQueueDao.updateStatus(queueItem.id, SyncQueueEntity.STATUS_SYNCED, null)
            SaleSyncLog.event(
                clientSaleId = clientUuid,
                queueId = queueItem.id,
                status = SyncQueueEntity.STATUS_SYNCED,
                endpoint = "/api/sales",
                result = "HTTP_${response.code()}",
                serverSaleId = serverId,
            )
            syncMetadataDao.insert(
                SyncMetadataEntity(
                    key = SyncMetadataEntity.KEY_SALES_PUSH,
                    lastSyncedAt = now,
                    lastSyncSuccess = true
                )
            )
            Result.success(serverId)
        } catch (e: Exception) {
            val errType = e.javaClass.simpleName
            val errMsg = e.message?.take(500)
            // No HTTP code → outcome unknown; never restore stock here.
            syncQueueDao.incrementRetryWithHttp(queueItem.id, errMsg, null)
            val attempts = queueItem.retryCount + 1
            val markFailed = SyncPolicy.shouldMarkFailed(null, attempts, e.message)
            if (markFailed) {
                syncQueueDao.updateStatusWithHttp(
                    queueItem.id,
                    SyncQueueEntity.STATUS_FAILED,
                    errMsg,
                    null,
                )
            } else {
                syncQueueDao.updateStatusWithHttp(
                    queueItem.id,
                    SyncQueueEntity.STATUS_PENDING,
                    errMsg,
                    null,
                )
            }
            SaleSyncLog.event(
                clientSaleId = queueItem.clientSaleUuid,
                queueId = queueItem.id,
                status = if (markFailed) SyncQueueEntity.STATUS_FAILED else SyncQueueEntity.STATUS_PENDING,
                attempt = attempts,
                endpoint = "/api/sales",
                result = "NETWORK_$errType",
                action = if (markFailed) "retain_failed" else "retry",
            )
            Result.failure(e)
        }
    }

    /**
     * For confirmed server rejections (sale not committed), restore local deductions
     * exactly once and mark the queue row [SyncQueueEntity.STATUS_REJECTED] so catalogue
     * refresh can proceed. Unknown / 409 / timeout outcomes are never restored.
     *
     * Stock restore + durable marker run in one SQLite transaction so a crash cannot
     * double-restore or leave a reconciled flag without restore (and vice versa).
     */
    suspend fun maybeReconcileFailedSale(queueItem: SyncQueueEntity): Boolean {
        // Require a Room database handle so restore + marker are atomic. Never
        // restore outside a transaction (could leave stock changed without marker).
        val db = database
        if (db == null) {
            Log.w(TAG, "Skip failed-sale reconcile: AppDatabase not provided")
            return false
        }
        return db.withTransaction {
            reconcileFailedSaleUnlocked(queueItem)
        }
    }

    private suspend fun reconcileFailedSaleUnlocked(queueItem: SyncQueueEntity): Boolean {
        val fresh = syncQueueDao.getById(queueItem.id) ?: return false
        if (!FailedSaleReconciliation.shouldRestoreLocalStock(
                status = fresh.status,
                stockReconciledAt = fresh.stockReconciledAt,
                lastHttpStatus = fresh.lastHttpStatus,
                lastError = fresh.lastError,
            )
        ) {
            return false
        }
        val httpCode = FailedSaleReconciliation.inferHttpStatus(
            fresh.lastHttpStatus,
            fresh.lastError,
        )
        val items = saleItemDao.getBySaleLocalId(fresh.saleLocalId)
        val now = System.currentTimeMillis()
        val claimed = syncQueueDao.markStockReconciledIfNeeded(
            id = fresh.id,
            rejectedStatus = SyncQueueEntity.STATUS_REJECTED,
            reconciledAt = now,
            httpStatus = httpCode,
            error = fresh.lastError,
        )
        if (claimed == 0) return false
        for (item in items) {
            productDao.restoreStock(item.productId, item.quantity.toDouble())
        }
        SaleSyncLog.event(
            clientSaleId = fresh.clientSaleUuid,
            queueId = fresh.id,
            status = SyncQueueEntity.STATUS_REJECTED,
            endpoint = "/api/sales",
            httpStatus = httpCode,
            result = "STOCK_RESTORED",
            action = "reconcile_rejected",
        )
        Log.i(
            TAG,
            "Reconciled rejected sale queue id=${fresh.id}: restored ${items.size} line(s)",
        )
        return true
    }

    /** Sweep existing FAILED rows that are confirmed rejections (e.g. after app upgrade). */
    suspend fun reconcileConfirmedRejectedSales(): Int = withContext(Dispatchers.IO) {
        var n = 0
        for (item in syncQueueDao.getByStatus(SyncQueueEntity.STATUS_FAILED)) {
            if (maybeReconcileFailedSale(item)) n++
        }
        n
    }

    suspend fun getPendingSyncCount(): Int = withContext(Dispatchers.IO) {
        syncQueueDao.countByStatus(SyncQueueEntity.STATUS_PENDING)
    }

    /** Upload queued sales before pulling catalog (avoids stale stock overwriting local deductions). */
    suspend fun pushPendingSales(token: String): Int = withContext(Dispatchers.IO) {
        drainPendingSales(token).pushed
    }

    suspend fun drainPendingSales(token: String): PushDrainResult = withContext(Dispatchers.IO) {
        val orphans = syncQueueDao.requeueOrphanedSyncing()
        if (orphans > 0) {
            Log.w(TAG, "Requeued $orphans orphaned syncing sale(s) for upload")
            SaleSyncLog.event(
                clientSaleId = null,
                status = SyncQueueEntity.STATUS_PENDING,
                result = "REQUEUED_ORPHAN_SYNCING",
                action = "retry",
                attempt = orphans,
            )
        }
        // Restore stock for confirmed rejections before requeue so they become
        // STATUS_REJECTED and no longer block catalogue refresh.
        val reconciled = reconcileConfirmedRejectedSales()
        if (reconciled > 0) {
            Log.i(TAG, "Reconciled $reconciled confirmed-rejected sale(s)")
        }
        syncQueueDao.requeueRetriableFailed(SyncPolicy.MAX_PUSH_ATTEMPTS)
        val recovered = syncQueueDao.requeueRecoverableFailed()
        if (recovered > 0) {
            Log.w(TAG, "Requeued $recovered recoverable failed sale(s)")
        }
        val adminSalesRetry = syncQueueDao.requeueAdminSalesPermissionFailed()
        if (adminSalesRetry > 0) {
            Log.i(TAG, "Requeued $adminSalesRetry sale(s) after legacy admin sales permission fix")
            SaleSyncLog.event(
                clientSaleId = null,
                status = SyncQueueEntity.STATUS_PENDING,
                result = "REQUEUE_ADMIN_SALES_PERM",
                action = "retry",
                attempt = adminSalesRetry,
            )
        }
        var pushed = 0
        var hadRetryableFailures = false
        for (item in syncQueueDao.getByStatus(SyncQueueEntity.STATUS_PENDING)) {
            if (SyncPolicy.isPastDeadline(item.createdAt)) {
                Log.w(
                    TAG,
                    "Sale queue id=${item.id} older than 3-day warn window — still retained; uploading",
                )
            }
            SaleSyncLog.event(
                clientSaleId = item.clientSaleUuid,
                queueId = item.id,
                status = SyncQueueEntity.STATUS_PENDING,
                attempt = item.retryCount + 1,
                action = "drain",
            )
            pushSale(token, item).onSuccess {
                pushed++
                Log.i(TAG, "Uploaded sale localId=${item.saleLocalId} -> server id=$it")
            }.onFailure {
                hadRetryableFailures = true
                Log.w(TAG, "Push failed for queue id ${item.id}: $it")
            }
        }
        val remaining = syncQueueDao.countOpenUploads()
        val oldestPending = syncQueueDao.oldestCreatedAt(SyncQueueEntity.STATUS_PENDING)
        val oldestSyncing = syncQueueDao.oldestCreatedAt(SyncQueueEntity.STATUS_SYNCING)
        val oldest = listOfNotNull(oldestPending, oldestSyncing).minOrNull()
        val age = if (oldest != null) SyncPolicy.ageMs(oldest) else 0L
        if (pushed > 0) {
            Log.i(TAG, "drainPendingSales: uploaded $pushed sale(s), remaining=$remaining")
        }
        SaleSyncLog.event(
            clientSaleId = null,
            result = if (remaining == 0) "QUEUE_EMPTY" else "QUEUE_OPEN_$remaining",
            action = "drain_complete",
            attempt = pushed,
        )
        syncQueueDao.pruneSyncedOlderThan(System.currentTimeMillis() - SyncPolicy.SYNC_DEADLINE_MS)
        PushDrainResult(pushed, remaining, age, hadRetryableFailures || remaining > 0)
    }

    suspend fun getLastSyncedAt(key: String): Long? = withContext(Dispatchers.IO) {
        syncMetadataDao.get(key)?.lastSyncedAt
    }

    /**
     * Full pull from Render master DB: Room product/customer tables + JSON cache for WebView pages.
     */
    suspend fun pullEnterpriseData(token: String): Result<Unit> = withContext(Dispatchers.IO) {
        try {
            val bearer = "Bearer $token"
            val base = baseUrl.trimEnd('/')
            val now = System.currentTimeMillis()
            val bundleRes = api.getUrl("$base/api/enterprise/offline-bundle", bearer)
            if (bundleRes.isSuccessful) {
                val body = bundleRes.body()?.string() ?: "{}"
                enterpriseCacheDao.put(
                    EnterpriseCacheEntity("offline_bundle", body, now)
                )
                val root = org.json.JSONObject(body)
                val suppliers = root.optJSONArray("suppliers")
                if (suppliers != null) {
                    val entities = mutableListOf<SupplierEntity>()
                    for (i in 0 until suppliers.length()) {
                        val o = suppliers.getJSONObject(i)
                        entities.add(
                            SupplierEntity(
                                id = o.getInt("id"),
                                businessName = o.getString("business_name"),
                                phone = o.optString("phone", null).takeIf { it.isNotEmpty() },
                                whatsappNumber = o.optString("whatsapp_number", null).takeIf { it.isNotEmpty() },
                                balance = o.optDouble("balance", 0.0),
                                serverSyncedAt = now,
                            )
                        )
                    }
                    supplierDao.deleteAll()
                    if (entities.isNotEmpty()) supplierDao.insertAll(entities)
                }
                val branches = root.optJSONArray("branches")
                if (branches != null) {
                    val entities = mutableListOf<BranchEntity>()
                    for (i in 0 until branches.length()) {
                        val o = branches.getJSONObject(i)
                        entities.add(
                            BranchEntity(
                                id = o.getInt("id"),
                                name = o.getString("name"),
                                code = o.optString("code", null).takeIf { it.isNotEmpty() },
                                isDefault = o.optBoolean("is_default", false),
                                serverSyncedAt = now,
                            )
                        )
                    }
                    branchDao.deleteAll()
                    if (entities.isNotEmpty()) branchDao.insertAll(entities)
                }
                val pos = root.optJSONArray("purchase_orders")
                if (pos != null) {
                    enterpriseCacheDao.put(
                        EnterpriseCacheEntity("open_purchase_orders", pos.toString(), now)
                    )
                }
            }
            val suppliersRes = api.getUrl("$base/api/enterprise/suppliers", bearer)
            if (suppliersRes.isSuccessful) {
                enterpriseCacheDao.put(
                    EnterpriseCacheEntity(
                        "suppliers_list",
                        suppliersRes.body()?.string() ?: "[]",
                        now,
                    )
                )
            }
            Result.success(Unit)
        } catch (e: Exception) {
            Log.w(TAG, "pullEnterpriseData partial failure", e)
            Result.failure(e)
        }
    }

    /** Products, store settings, and queued mutations — always run on sync. */
    suspend fun syncEssentials(context: Context, token: String): Result<Unit> = withContext(Dispatchers.IO) {
        try {
            pullProductsAndCustomers(token).getOrElse { return@withContext Result.failure(it) }
            persistStoreSettings(context, token)
            pushOfflineMutations(token)
            Result.success(Unit)
        } catch (e: Exception) {
            Log.e(TAG, "syncEssentials failed", e)
            Result.failure(e)
        }
    }

    /** Optional offline JSON/HTML cache — skip when [fullCache] is false (e.g. frequent background sync). */
    suspend fun prefetchApiCache(token: String, fullCache: Boolean): Result<MasterSyncResult> = withContext(Dispatchers.IO) {
        if (!fullCache) {
            return@withContext Result.success(MasterSyncResult(0, 0, 0, 0))
        }
        try {
            pullEnterpriseData(token)
            val cacheApi = SyncWorker.createApi(baseUrl, readTimeoutSec = 12)
            val bearer = "Bearer $token"
            val base = baseUrl.trimEnd('/')
            val now = System.currentTimeMillis()
            val cacheEntries = mutableListOf<ApiCacheEntity>()
            var apiOk = 0
            var apiFail = 0

            for (fullPath in MasterSyncEndpoints.apiPathsForSync()) {
                val pathOnly = fullPath.substringBefore('?')
                val query = fullPath.substringAfter('?', "").takeIf { it.isNotEmpty() }
                val cacheKey = OfflineCacheKeys.forGet(pathOnly, query)
                val url = base + fullPath
                val res = try {
                    cacheApi.getUrl(url, bearer)
                } catch (e: Exception) {
                    apiFail++
                    Log.w(TAG, "Cache prefetch failed for $fullPath: $e")
                    continue
                }
                if (res.isSuccessful) {
                    val body = res.body()?.string() ?: "[]"
                    val contentType = res.headers()["Content-Type"] ?: "application/json"
                    cacheEntries.add(
                        ApiCacheEntity(cacheKey, body, contentType, res.code(), now)
                    )
                    apiOk++
                } else {
                    apiFail++
                    Log.w(TAG, "Cache miss for $fullPath: HTTP ${res.code()}")
                }
            }

            if (cacheEntries.isNotEmpty()) {
                apiCacheDao.deleteAll()
                apiCacheDao.putAll(cacheEntries)
            }

            syncMetadataDao.insert(
                SyncMetadataEntity(
                    key = SyncMetadataEntity.KEY_MASTER_CACHE,
                    lastSyncedAt = now,
                    lastSyncSuccess = apiFail == 0,
                )
            )

            Result.success(
                MasterSyncResult(
                    apiEndpointsCached = apiOk,
                    apiEndpointsFailed = apiFail,
                    webPagesCached = 0,
                    laybyPaymentCaches = 0,
                )
            )
        } catch (e: Exception) {
            Log.e(TAG, "prefetchApiCache failed", e)
            Result.failure(e)
        }
    }

    suspend fun syncMasterDatabase(context: Context, token: String, fullCache: Boolean = true): Result<MasterSyncResult> =
        withContext(Dispatchers.IO) {
            try {
                syncEssentials(context, token).getOrElse { return@withContext Result.failure(it) }
                val cache = prefetchApiCache(token, fullCache).getOrElse { e ->
                    Log.w(TAG, "Optional cache prefetch failed (essentials OK)", e)
                    MasterSyncResult(0, 0, 0, 0)
                }
                Result.success(cache)
            } catch (e: Exception) {
                Log.e(TAG, "syncMasterDatabase failed", e)
                Result.failure(e)
            }
        }

    suspend fun pushOfflineMutations(token: String): Int = withContext(Dispatchers.IO) {
        drainOfflineMutations(token).pushed
    }

    suspend fun drainOfflineMutations(token: String): PushDrainResult = withContext(Dispatchers.IO) {
        offlineMutationDao.requeueRetriableFailed(SyncPolicy.MAX_PUSH_ATTEMPTS)
        val bearer = "Bearer $token"
        val base = baseUrl.trimEnd('/')
        var pushed = 0
        var hadRetryableFailures = false
        val pending = offlineMutationDao.getByStatus(OfflineMutationEntity.STATUS_PENDING)
        for (m in pending) {
            try {
                val url = base + m.path
                val mediaType = (m.contentType ?: "application/json").substringBefore(';').toMediaType()
                val body = (m.requestBody ?: "{}").toRequestBody(mediaType)
                val res = when (m.method.uppercase()) {
                    "POST" -> api.postUrl(url, bearer, body)
                    "PUT" -> api.putUrl(url, bearer, body)
                    "PATCH" -> api.postUrl(url, bearer, body)
                    "DELETE" -> api.deleteUrl(url, bearer)
                    else -> continue
                }
                if (res.isSuccessful) {
                    offlineMutationDao.updateStatus(m.id, OfflineMutationEntity.STATUS_SYNCED, null)
                    pushed++
                } else {
                    val code = res.code()
                    val err = res.errorBody()?.string() ?: "HTTP $code"
                    val attempts = m.retryCount + 1
                    val retryable = SyncPolicy.isRetryableHttp(code) ||
                        SyncPolicy.isRetryableErrorMessage(err)
                    val status = if (!retryable || attempts >= SyncPolicy.MAX_PUSH_ATTEMPTS) {
                        OfflineMutationEntity.STATUS_FAILED
                    } else {
                        hadRetryableFailures = true
                        OfflineMutationEntity.STATUS_PENDING
                    }
                    offlineMutationDao.updateStatusIncrementRetry(m.id, status, err.take(500))
                }
            } catch (e: Exception) {
                hadRetryableFailures = true
                offlineMutationDao.updateStatusIncrementRetry(
                    m.id,
                    OfflineMutationEntity.STATUS_PENDING,
                    e.message?.take(500),
                )
            }
        }
        val remaining = offlineMutationDao.countByStatus(OfflineMutationEntity.STATUS_PENDING)
        val oldest = offlineMutationDao.oldestCreatedAt(OfflineMutationEntity.STATUS_PENDING)
        val age = if (oldest != null) SyncPolicy.ageMs(oldest) else 0L
        PushDrainResult(pushed, remaining, age, hadRetryableFailures || remaining > 0)
    }
}
