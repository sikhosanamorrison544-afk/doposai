package com.pos.mobile.ui

import com.pos.mobile.data.local.entity.ProductEntity
import com.pos.mobile.data.remote.ProductDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Stage 1 Android checkout stock gate: online uses server snapshot; offline uses Room.
 */
class CheckoutStockGateTest {

    private fun entity(
        id: Int = 7523,
        name: String = "6mm solar cable",
        stock: Double,
        reserved: Double = 0.0,
    ) = ProductEntity(
        id = id,
        name = name,
        barcode = "AUTO-000553",
        categoryId = null,
        stockQty = stock,
        reservedQty = reserved,
        sellingPrice = 1.0,
        costPrice = 0.5,
        isActive = true,
        serverSyncedAt = 0L,
    )

    private fun dto(
        id: Int = 7523,
        name: String = "6mm solar cable",
        stock: Double,
        reserved: Double = 0.0,
        availableQty: String? = null,
    ) = ProductDto(
        id = id,
        name = name,
        barcode = "AUTO-000553",
        category_id = null,
        stock_qty = stock,
        reserved_qty = reserved,
        availableQty = availableQty,
        selling_price = 1.0,
        cost_price = 0.5,
        is_active = true,
    )

    private fun line(product: ProductEntity, qty: Int) =
        CartLine(product = product, quantity = qty, discount = 0.0)

    @Test
    fun prefer_availableQty_when_present() {
        val snap = CheckoutStockGate.snapshotFromDto(
            dto(stock = 94.0, reserved = 10.0, availableQty = "84.0000"),
        )
        assertEquals(84.0, snap.available, 0.0001)
        assertEquals(94.0, snap.onHand, 0.0001)
        assertEquals(10.0, snap.reserved, 0.0001)
    }

    @Test
    fun fallback_stock_minus_reserved_when_availableQty_absent() {
        assertEquals(
            94.0,
            CheckoutStockGate.availableFromDto(dto(stock = 94.0, reserved = 0.0)),
            0.0001,
        )
        assertEquals(
            20.0,
            CheckoutStockGate.availableFromDto(dto(stock = 94.0, reserved = 74.0)),
            0.0001,
        )
    }

    @Test
    fun online_room_20_server_94_qty_39_passes() {
        val room = entity(stock = 20.0)
        val lines = listOf(line(room, 39))
        val server = mapOf(
            7523 to CheckoutStockGate.snapshotFromDto(dto(stock = 94.0, availableQty = "94.0000")),
        )
        val msg = CheckoutStockGate.onlineGateMessage(lines, Result.success(server))
        assertNull(msg)
    }

    @Test
    fun online_room_20_server_20_qty_39_rejects() {
        val room = entity(stock = 20.0)
        val lines = listOf(line(room, 39))
        val server = mapOf(
            7523 to CheckoutStockGate.snapshotFromDto(dto(stock = 20.0, availableQty = "20.0000")),
        )
        val msg = CheckoutStockGate.onlineGateMessage(lines, Result.success(server))
        assertNotNull(msg)
        assertTrue(msg!!.contains("Insufficient stock"))
        assertTrue(msg.contains("Available: 20"))
    }

    @Test
    fun offline_room_20_qty_39_rejects() {
        val room = entity(stock = 20.0)
        val lines = listOf(line(room, 39))
        val msg = CheckoutStockGate.offlineGateMessage(lines, mapOf(7523 to room))
        assertNotNull(msg)
        assertTrue(msg!!.contains("Insufficient stock"))
        assertTrue(msg.contains("Available: 20"))
    }

    @Test
    fun online_refresh_failure_does_not_bypass_validation() {
        val room = entity(stock = 20.0)
        val lines = listOf(line(room, 39))
        val msg = CheckoutStockGate.onlineGateMessage(
            lines,
            Result.failure(Exception("HTTP 401")),
        )
        assertNotNull(msg)
        assertTrue(msg!!.contains("could not refresh stock"))
        assertTrue(msg.contains("HTTP 401"))
    }

    @Test
    fun online_missing_product_in_api_response_rejects() {
        val room = entity(stock = 20.0)
        val lines = listOf(line(room, 39))
        val msg = CheckoutStockGate.onlineGateMessage(lines, Result.success(emptyMap()))
        assertNotNull(msg)
        assertTrue(msg!!.contains("missing product"))
    }

    @Test
    fun offline_allows_when_room_has_enough() {
        val room = entity(stock = 94.0)
        val lines = listOf(line(room, 39))
        assertNull(CheckoutStockGate.offlineGateMessage(lines, mapOf(7523 to room)))
    }

    @Test
    fun bearer_header_normalization() {
        assertEquals("Bearer abc", CheckoutStockRefresh.bearerHeader("abc"))
        assertEquals("Bearer abc", CheckoutStockRefresh.bearerHeader("Bearer abc"))
    }

    @Test
    fun web_pos_rules_room_checkout_still_delegates() {
        val room = entity(stock = 20.0)
        val issues = WebPosRules.checkoutStockIssues(
            listOf(line(room, 39)),
            mapOf(7523 to room),
        )
        assertNotNull(issues)
        assertTrue(issues!!.contains("Available: 20"))
    }
}
