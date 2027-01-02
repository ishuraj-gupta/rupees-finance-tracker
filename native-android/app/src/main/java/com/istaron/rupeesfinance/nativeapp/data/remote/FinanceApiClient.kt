package com.istaron.rupeesfinance.nativeapp.data.remote

import android.content.Context
import com.istaron.rupeesfinance.nativeapp.BuildConfig
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class FinanceApiClient(context: Context) {
    val cookieJar = SessionCookieJar(context.applicationContext)
    private val baseUrl = BuildConfig.API_BASE_URL.trimEnd('/')
    private val host = baseUrl.toHttpUrl().host
    private val jsonMedia = "application/json; charset=utf-8".toMediaType()
    @Volatile
    private var csrfTokenCache: String = ""

    private val client = OkHttpClient.Builder()
        .cookieJar(cookieJar)
        .connectTimeout(25, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .build()

    fun setCsrfToken(token: String) {
        if (token.isNotBlank()) csrfTokenCache = token
    }

    private fun resolveCsrf(): String {
        val fromCookie = cookieJar.getCookieValue(host, "rf_csrf_token")
        return fromCookie.ifBlank { csrfTokenCache }
    }

    fun getJson(path: String): Pair<Int, JSONObject> {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .get()
            .build()
        client.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            val json = runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
            return resp.code to json
        }
    }

    fun postJson(path: String, body: JSONObject): Pair<Int, JSONObject> {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .addHeader("X-CSRF-Token", resolveCsrf())
            .post(body.toString().toRequestBody(jsonMedia))
            .build()
        client.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            val json = runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
            val newCsrf = json.optString("csrf_token", "")
            if (newCsrf.isNotBlank()) setCsrfToken(newCsrf)
            return resp.code to json
        }
    }

    fun deleteJson(path: String): Pair<Int, JSONObject> {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .addHeader("X-CSRF-Token", resolveCsrf())
            .delete()
            .build()
        client.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            val json = runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
            return resp.code to json
        }
    }
}
