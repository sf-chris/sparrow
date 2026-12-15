package com.streamsparrow.tv

import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

/** The server said no: its status and its own words. */
class ApiError(val status: Int, message: String) : IOException(message)

/** Sparrow's API, plain: JSON over HttpURLConnection. */
object Api {
    private val agent = "SparrowTV/${BuildConfig.VERSION_CODE}"

    fun call(
        base: String,
        method: String,
        path: String,
        body: JSONObject? = null,
        token: String? = null,
        readTimeoutMs: Int = 15_000,
    ): JSONObject {
        val connection = URL(base + path).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            connection.connectTimeout = 10_000
            connection.readTimeout = readTimeoutMs
            connection.useCaches = false
            connection.setRequestProperty("X-Sparrow-Request", "1")
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("User-Agent", agent)
            if (token != null) connection.setRequestProperty("Authorization", "Screen $token")
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val status = connection.responseCode
            val stream = if (status >= 400) connection.errorStream else connection.inputStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            if (status >= 400) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrNull()
                throw ApiError(status, if (detail.isNullOrBlank()) "HTTP $status" else detail)
            }
            return if (text.isBlank()) JSONObject() else JSONObject(text)
        } finally {
            connection.disconnect()
        }
    }

    fun download(url: String, into: File) {
        val connection = URL(url).openConnection() as HttpURLConnection
        try {
            connection.connectTimeout = 10_000
            connection.readTimeout = 60_000
            connection.setRequestProperty("User-Agent", agent)
            if (connection.responseCode != 200) throw ApiError(connection.responseCode, "HTTP ${connection.responseCode}")
            connection.inputStream.use { input -> into.outputStream().use { input.copyTo(it) } }
        } finally {
            connection.disconnect()
        }
    }
}
