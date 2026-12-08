package com.pos.mobile.ui

import com.pos.mobile.data.local.entity.ProductEntity
import com.pos.mobile.data.remote.ProductDto

/**
 * Stage 1: online checkout stock gate uses a fresh server snapshot for cart lines only.
 * Offline checkout continues to use Room [ProductEntity] quantities.
 *
 * Does not write Room or touch the sync queue.
 */
data class CheckoutStockSnapshot(
    val productId: Int,
    val name: String,
    val onHand: Double,
    val reserved: Double,
    val available: Double,
)

object CheckoutStockGate {

    fun availableFromDto(dto: ProductDto): Double {
        val fromAvailableQty = dto.availableQty?.trim()?.takeIf { it.isNotEmpty() }?.toDoubleOrNull()
        if (fromAvailableQty != null) return fromAvailableQty
        return dto.stock_qty - dto.reserved_qty
    }

    fun snapshotFromDto(dto: ProductDto): CheckoutStockSnapshot {
        val onHand = dto.stock_qty
        val reserved = dto.reserved_qty
        val available = availableFromDto(dto)
        return CheckoutStockSnapshot(
            productId = dto.id,
            name = dto.name,
            onHand = onHand,
            reserved = reserved,
            available = available,
        )
    }

    fun snapshotFromEntity(entity: ProductEntity): CheckoutStockSnapshot =
        CheckoutStockSnapshot(
            productId = entity.id,
            name = entity.name,
            onHand = entity.stockQty,
            reserved = entity.reservedQty,
            available = entity.stockQty - entity.reservedQty,
        )

    /**
     * Validate cart lines against [snapshotsById].
     * Missing product IDs are hard failures (never silent allow).
     */
    fun checkoutStockIssues(
        lines: List<CartLine>,
        snapshotsById: Map<Int, CheckoutStockSnapshot>,
    ): String? {
        val issues = mutableListOf<String>()
        for (line in lines) {
            val requested = CartMath.normalizedQty(line.quantity)
            val snap = snapshotsById[line.product.id]
            if (snap == null) {
                issues += "${line.product.name} - Product not found in stock refresh (id=${line.product.id})"
                continue
            }
            val available = snap.available
            val reserved = snap.reserved
            val totalStock = snap.onHand
            val displayName = snap.name.ifBlank { line.product.name }
            when {
                available <= 0 ->
                    issues += "$displayName - Out of stock (Available: 0, Reserved: $reserved, Total: $totalStock, Requested: $requested)"
                available < requested ->
                    issues += "$displayName - Insufficient stock (Available: $available, Reserved: $reserved, Total: $totalStock, Requested: $requested)"
            }
        }
        return issues.takeIf { it.isNotEmpty() }?.joinToString("; ")
    }

    /**
     * Online path: refresh must succeed and cover every cart product id.
     * A failed refresh must never be treated as "stock available".
     */
    fun onlineGateMessage(
        lines: List<CartLine>,
        refresh: Result<Map<Int, CheckoutStockSnapshot>>,
    ): String? {
        val snapshots = refresh.getOrElse { err ->
            return "Transaction blocked: could not refresh stock from server (${err.message ?: "network error"}). Receipt will NOT be printed."
        }
        val missing = lines.map { it.product.id }.toSet() - snapshots.keys
        if (missing.isNotEmpty()) {
            val names = lines.filter { it.product.id in missing }.joinToString(", ") { it.product.name }
            return "Transaction blocked: stock refresh missing product(s): $names. Receipt will NOT be printed."
        }
        val issues = checkoutStockIssues(lines, snapshots) ?: return null
        return "Transaction blocked: $issues. Receipt will NOT be printed."
    }

    /** Offline path: Room snapshots only. */
    fun offlineGateMessage(
        lines: List<CartLine>,
        roomProductsById: Map<Int, ProductEntity>,
    ): String? {
        val snapshots = lines.mapNotNull { line ->
            val entity = roomProductsById[line.product.id] ?: line.product
            line.product.id to snapshotFromEntity(entity)
        }.toMap()
        val issues = checkoutStockIssues(lines, snapshots) ?: return null
        return "Transaction blocked: $issues. Receipt will NOT be printed."
    }
}
