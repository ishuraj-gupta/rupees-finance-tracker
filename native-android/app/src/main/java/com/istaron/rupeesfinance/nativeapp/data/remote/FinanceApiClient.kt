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

    private fun tryRefreshSession(): Boolean {
        val req = Request.Builder()
            .url("$baseUrl/api/auth/refresh")
            .addHeader("X-CSRF-Token", resolveCsrf())
            .post("{}".toRequestBody(jsonMedia))
            .build()
        return runCatching {
            client.newCall(req).execute().use { resp ->
                resp.isSuccessful
            }
        }.getOrDefault(false)
    }

    fun getJson(path: String, allowRefresh: Boolean = true): Pair<Int, JSONObject> {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .get()
            .build()
        client.newCall(req).execute().use { resp ->
            if (resp.code == 401 && allowRefresh && !path.startsWith("/api/auth/")) {
                resp.close()
                if (tryRefreshSession()) {
                    return getJson(path, allowRefresh = false)
                }
            }
            val raw = resp.body?.string().orEmpty()
            val json = runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
            val csrf = json.optString("csrf_token", "")
            if (csrf.isNotBlank()) setCsrfToken(csrf)
            return resp.code to json
        }
    }

    fun postJson(path: String, body: JSONObject, allowRefresh: Boolean = true): Pair<Int, JSONObject> {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .addHeader("X-CSRF-Token", resolveCsrf())
            .post(body.toString().toRequestBody(jsonMedia))
            .build()
        client.newCall(req).execute().use { resp ->
            if (resp.code == 401 && allowRefresh && path != "/api/login" && path != "/api/register" && !path.startsWith("/api/auth/")) {
                resp.close()
                if (tryRefreshSession()) {
                    return postJson(path, body, allowRefresh = false)
                }
            }
            val raw = resp.body?.string().orEmpty()
            val json = runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
            val newCsrf = json.optString("csrf_token", "")
            if (newCsrf.isNotBlank()) setCsrfToken(newCsrf)
            return resp.code to json
        }
    }

    fun deleteJson(path: String, allowRefresh: Boolean = true): Pair<Int, JSONObject> {
        val req = Request.Builder()
            .url("$baseUrl$path")
            .addHeader("X-CSRF-Token", resolveCsrf())
            .delete()
            .build()
        client.newCall(req).execute().use { resp ->
            if (resp.code == 401 && allowRefresh) {
                resp.close()
                if (tryRefreshSession()) {
                    return deleteJson(path, allowRefresh = false)
                }
            }
            val raw = resp.body?.string().orEmpty()
            val json = runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
            return resp.code to json
        }
    }
}
