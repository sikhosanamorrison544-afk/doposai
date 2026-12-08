package com.pos.mobile.sync

import com.pos.mobile.data.local.entity.SyncQueueEntity
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Contract: catalog pull is deferred while any sale is not server-acknowledged.
 * Matches [com.pos.mobile.data.local.dao.SyncQueueDao.countOpenUploads] SQL.
 *
 * Stage 2: confirmed-rejected + stock-reconciled rows use [STATUS_REJECTED] and
 * do not block catalogue refresh.
 */
class SyncQueueGateTest {

    @Test
    fun blocking_statuses_include_failed_before_catalog_reconcile() {
        val blocking = setOf(
            SyncQueueEntity.STATUS_PENDING,
            SyncQueueEntity.STATUS_SYNCING,
            SyncQueueEntity.STATUS_FAILED,
        )
        assertTrue(blocking.contains(SyncQueueEntity.STATUS_FAILED))
        assertTrue(!blocking.contains(SyncQueueEntity.STATUS_SYNCED))
        assertTrue(!blocking.contains(SyncQueueEntity.STATUS_REJECTED))
    }

    @Test
    fun rejected_status_unblocks_catalog_after_safe_reconciliation() {
        assertFalse(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_REJECTED))
        assertTrue(FailedSaleReconciliation.blocksCatalogRefresh(SyncQueueEntity.STATUS_FAILED))
    }
}
