package com.pos.mobile.sync

/**
 * Decides whether a permanently failed sale upload is a **confirmed server rejection**
 * where the sale was not committed (safe to restore local stock) versus an unknown
 * or server-processed outcome (must never restore).
 *
 * Server idempotency: [client_sale_id] on POST /api/sales returns the existing sale
 * on success/retry (HTTP 200). HTTP 409 may mean the sale already exists — never restore.
 * Timeouts / network errors leave outcome unknown — never restore.
 */
object FailedSaleReconciliation {

    /**
     * True only when the HTTP response proves create_sale did not commit.
     * Never true for null status (timeout / transport failure).
     */
    fun isConfirmedUnprocessedRejection(httpCode: Int?, errorMessage: String? = null): Boolean {
        if (httpCode == null) return false
        // Existing sale / conflict — server may have processed; never restore.
        if (httpCode == 409) return false
        // Recoverable authz: keep failed for admin requeue; do not restore yet.
        if (httpCode == 403 && SyncPolicy.isRecoverableAdminSalesPermissionError(errorMessage)) {
            return false
        }
        return httpCode == 400 || httpCode == 403 || httpCode == 404 || httpCode == 422
    }

    /** Parse status from stored lastError when lastHttpStatus was not persisted. */
    fun inferHttpStatus(lastHttpStatus: Int?, lastError: String?): Int? {
        if (lastHttpStatus != null && lastHttpStatus > 0) return lastHttpStatus
        val err = lastError ?: return null
        Regex("""(?i)\bHTTP\s*([1-5]\d{2})\b""").find(err)?.groupValues?.getOrNull(1)
            ?.toIntOrNull()?.let { return it }
        // Retrofit/OkHttp style without body: "HTTP 400"
        Regex("""(?i)^([1-5]\d{2})\b""").find(err.trim())?.groupValues?.getOrNull(1)
            ?.toIntOrNull()?.let { return it }
        return null
    }

    fun shouldRestoreLocalStock(
        status: String,
        stockReconciledAt: Long?,
        lastHttpStatus: Int?,
        lastError: String?,
    ): Boolean {
        if (stockReconciledAt != null) return false
        if (status != com.pos.mobile.data.local.entity.SyncQueueEntity.STATUS_FAILED) return false
        val code = inferHttpStatus(lastHttpStatus, lastError) ?: return false
        return isConfirmedUnprocessedRejection(code, lastError)
    }

    /** Catalog-blocking statuses (must match SyncQueueDao.countOpenUploads). */
    fun blocksCatalogRefresh(status: String): Boolean =
        status == com.pos.mobile.data.local.entity.SyncQueueEntity.STATUS_PENDING ||
            status == com.pos.mobile.data.local.entity.SyncQueueEntity.STATUS_SYNCING ||
            status == com.pos.mobile.data.local.entity.SyncQueueEntity.STATUS_FAILED
}
