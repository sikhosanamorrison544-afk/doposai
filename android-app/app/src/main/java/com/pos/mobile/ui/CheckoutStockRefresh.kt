package com.pos.mobile.ui

import com.pos.mobile.data.remote.ApiService
import retrofit2.HttpException
import java.io.IOException

/**
 * Fetches fresh stock for cart product IDs from GET /api/products using the same
 * Authorization bearer as sale upload (JWT branch context). Does not write Room
 * or touch the sync queue.
 */
object CheckoutStockRefresh {

    private const val PAGE_SIZE = 500
    private const val MAX_LIST_ROWS = 20_000

    fun bearerHeader(authToken: String): String {
        val trimmed = authToken.trim()
        return if (trimmed.startsWith("Bearer ", ignoreCase = true)) trimmed else "Bearer $trimmed"
    }

    /**
     * Page through products until every [productIds] entry is found or the list ends.
     * Fails on HTTP/network errors; fails if any requested id is missing after the scan.
     */
    suspend fun fetchSnapshots(
        api: ApiService,
        authToken: String,
        productIds: Set<Int>,
    ): Result<Map<Int, CheckoutStockSnapshot>> {
        if (productIds.isEmpty()) return Result.success(emptyMap())
        val needed = productIds.toMutableSet()
        val found = LinkedHashMap<Int, CheckoutStockSnapshot>()
        val auth = bearerHeader(authToken)
        var offset = 0
        try {
            while (needed.isNotEmpty() && offset < MAX_LIST_ROWS) {
                val res = api.getProducts(auth, limit = PAGE_SIZE, offset = offset)
                if (!res.isSuccessful) {
                    val body = res.errorBody()?.string()?.take(200)
                    return Result.failure(
                        IOException("HTTP ${res.code()}${if (!body.isNullOrBlank()) ": $body" else ""}"),
                    )
                }
                val batch = res.body().orEmpty()
                if (batch.isEmpty()) break
                for (dto in batch) {
                    if (dto.id in needed) {
                        found[dto.id] = CheckoutStockGate.snapshotFromDto(dto)
                        needed.remove(dto.id)
                    }
                }
                offset += batch.size
                if (batch.size < PAGE_SIZE) break
            }
        } catch (e: HttpException) {
            return Result.failure(IOException("HTTP ${e.code()}: ${e.message()}", e))
        } catch (e: IOException) {
            return Result.failure(e)
        } catch (e: Exception) {
            return Result.failure(IOException(e.message ?: e.javaClass.simpleName, e))
        }
        if (needed.isNotEmpty()) {
            return Result.failure(
                IOException("Products missing from API response: ${needed.sorted().joinToString(",")}"),
            )
        }
        return Result.success(found)
    }
}
