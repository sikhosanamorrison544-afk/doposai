package com.pos.mobile.sync

import com.pos.mobile.data.local.entity.SyncQueueEntity
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FailedSaleReconciliationTest {

    @Test
    fun confirmed_rejection_400_insufficient_stock_restores() {
        assertTrue(
            FailedSaleReconciliation.isConfirmedUnprocessedRejection(
                400,
                """{"detail":"Insufficient stock for '6mm solar cable' at this branch. Available: 20.0000, Requested: 39.0000"}""",
            ),
        )
        assertTrue(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_FAILED,
                stockReconciledAt = null,
                lastHttpStatus = 400,
                lastError = "Insufficient stock",
            ),
        )
    }

    @Test
    fun repeated_recovery_does_not_restore_when_marker_set() {
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_FAILED,
                stockReconciledAt = 1L,
                lastHttpStatus = 400,
                lastError = "Insufficient stock",
            ),
        )
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_REJECTED,
                stockReconciledAt = 1L,
                lastHttpStatus = 400,
                lastError = "Insufficient stock",
            ),
        )
    }

    @Test
    fun http_409_existing_sale_never_restores() {
        assertFalse(
            FailedSaleReconciliation.isConfirmedUnprocessedRejection(
                409,
                "client_sale_id already used for a different branch",
            ),
        )
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_FAILED,
                stockReconciledAt = null,
                lastHttpStatus = 409,
                lastError = "client_sale_id already used for a different branch",
            ),
        )
    }

    @Test
    fun timeout_unknown_outcome_never_restores() {
        assertFalse(FailedSaleReconciliation.isConfirmedUnprocessedRejection(null, "timeout"))
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_FAILED,
                stockReconciledAt = null,
                lastHttpStatus = null,
                lastError = "timeout connecting",
            ),
        )
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_PENDING,
                stockReconciledAt = null,
                lastHttpStatus = null,
                lastError = "timeout",
            ),
        )
    }

    @Test
    fun pending_and_syncing_never_restored() {
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_PENDING,
                stockReconciledAt = null,
                lastHttpStatus = 400,
                lastError = "x",
            ),
        )
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_SYNCING,
                stockReconciledAt = null,
                lastHttpStatus = 400,
                lastError = "x",
            ),
        )
    }

    @Test
    fun recoverable_admin_sales_403_does_not_restore() {
        assertFalse(
            FailedSaleReconciliation.isConfirmedUnprocessedRejection(
                403,
                "Permission denied: sales",
            ),
        )
    }

    @Test
    fun other_403_is_confirmed_rejection() {
        assertTrue(
            FailedSaleReconciliation.isConfirmedUnprocessedRejection(
                403,
                "Permission denied: branch.view",
            ),
        )
    }

    @Test
    fun infer_http_status_from_error_string() {
        assertEquals(400, FailedSaleReconciliation.inferHttpStatus(null, "HTTP 400: bad"))
        assertEquals(422, FailedSaleReconciliation.inferHttpStatus(null, "http 422 validation"))
        assertEquals(400, FailedSaleReconciliation.inferHttpStatus(400, "ignored"))
        assertNull(FailedSaleReconciliation.inferHttpStatus(null, "timeout connecting"))
    }

    @Test
    fun rejected_does_not_block_catalog_pending_failed_do() {
        assertTrue(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_PENDING))
        assertTrue(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_SYNCING))
        assertTrue(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_FAILED))
        assertFalse(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_REJECTED))
        assertFalse(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_SYNCED))
    }

    @Test
    fun process_restart_survives_via_reconciled_marker() {
        // After restart, row still has stockReconciledAt → no second restore.
        assertFalse(
            FailedSaleReconciliation.shouldRestoreLocalStock(
                status = SyncQueueEntity.STATUS_REJECTED,
                stockReconciledAt = 1_700_000_000_000L,
                lastHttpStatus = 400,
                lastError = "Insufficient stock",
            ),
        )
    }
}
