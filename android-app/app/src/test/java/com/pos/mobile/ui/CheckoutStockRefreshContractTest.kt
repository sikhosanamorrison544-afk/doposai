package com.pos.mobile.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Contract: Stage 1 stock refresh must not mutate Room or the sync queue.
 * Sale upload / local deduct remain the existing PosViewModel + SyncRepository paths.
 */
class CheckoutStockRefreshContractTest {

    @Test
    fun refresh_helper_has_no_dao_or_queue_fields() {
        val daoLike = CheckoutStockRefresh::class.java.declaredFields.any { field ->
            val typeName = field.type.name
            typeName.contains("Dao") ||
                typeName.contains("Room") ||
                typeName.contains("SyncQueue") ||
                typeName.contains("ProductEntity")
        }
        assertFalse("CheckoutStockRefresh must not hold DAO/Room/queue fields", daoLike)
    }

    @Test
    fun gate_does_not_deduct_or_touch_queue() {
        val names = CheckoutStockGate::class.java.declaredMethods.map { it.name }
        assertTrue(names.contains("onlineGateMessage"))
        assertTrue(names.contains("offlineGateMessage"))
        assertFalse(names.any { it.contains("deduct", ignoreCase = true) })
        assertFalse(names.any { it.contains("queue", ignoreCase = true) })
    }

    @Test
    fun product_dao_has_single_deduct_and_restore_pair() {
        val dao = com.pos.mobile.data.local.dao.ProductDao::class.java
        assertTrue(dao.methods.any { it.name == "deductStock" })
        assertTrue(dao.methods.any { it.name == "restoreStock" })
        assertTrue(
            "Expected a single deductStock overload",
            dao.methods.count { it.name == "deductStock" } == 1,
        )
        assertTrue(
            "Expected a single restoreStock overload",
            dao.methods.count { it.name == "restoreStock" } == 1,
        )
    }
}
