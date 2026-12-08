package com.pos.mobile.data.local.entity

import androidx.room.Entity
import androidx.room.PrimaryKey

/**
 * Queue table for unsynced transactions.
 * When a sale is created offline, it is written to sales/sale_items/payments
 * and a row is added here. The sync worker processes this table and POSTs to the API.
 */
@Entity(tableName = "sync_queue")
data class SyncQueueEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val saleLocalId: Long,
    val createdAt: Long,
    val retryCount: Int = 0,
    val lastError: String? = null,
    val status: String = STATUS_PENDING,
    /** Stable UUID sent as client_sale_id so server retries are idempotent. */
    val clientSaleUuid: String? = null,
    /** HTTP status from the last createSale response (null if network/unknown). */
    val lastHttpStatus: Int? = null,
    /**
     * When set, local stock for this rejected sale was restored exactly once.
     * Status should be [STATUS_REJECTED]; row is retained for audit.
     */
    val stockReconciledAt: Long? = null,
) {
    companion object {
        const val STATUS_PENDING = "pending"
        const val STATUS_SYNCING = "syncing"
        const val STATUS_SYNCED = "synced"
        const val STATUS_FAILED = "failed"
        /**
         * Confirmed server rejection; local stock restored; does not block catalogue refresh.
         * Sale/receipt rows remain for history.
         */
        const val STATUS_REJECTED = "rejected"
    }
}
