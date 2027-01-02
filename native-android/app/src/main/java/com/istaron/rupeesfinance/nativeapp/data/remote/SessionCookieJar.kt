package com.istaron.rupeesfinance.nativeapp.data.remote

import android.content.Context
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import org.json.JSONArray
import org.json.JSONObject

class SessionCookieJar(context: Context) : CookieJar {
    private val prefs = context.getSharedPreferences("rf_native_cookies", Context.MODE_PRIVATE)

    @Synchronized
    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        val current = loadAll(url.host).toMutableMap()
        val now = System.currentTimeMillis()
        for (c in cookies) {
            if (c.expiresAt < now) {
                current.remove(c.name)
            } else {
                current[c.name] = c
            }
        }
        val arr = JSONArray()
        for (c in current.values) {
            arr.put(
                JSONObject().apply {
                    put("name", c.name)
                    put("value", c.value)
                    put("domain", c.domain)
                    put("path", c.path)
                    put("expiresAt", c.expiresAt)
                    put("secure", c.secure)
                    put("httpOnly", c.httpOnly)
                },
            )
        }
        prefs.edit().putString(url.host, arr.toString()).apply()
    }

    @Synchronized
    override fun loadForRequest(url: HttpUrl): List<Cookie> {
        val now = System.currentTimeMillis()
        return loadAll(url.host).values.filter { it.expiresAt >= now && it.matches(url) }
    }

    @Synchronized
    fun getCookieValue(host: String, name: String): String {
        return loadAll(host)[name]?.value ?: ""
    }

    @Synchronized
    fun clear() {
        prefs.edit().clear().apply()
    }

    private fun loadAll(host: String): Map<String, Cookie> {
        val raw = prefs.getString(host, null) ?: return emptyMap()
        return try {
            val arr = JSONArray(raw)
            val map = LinkedHashMap<String, Cookie>()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val b = Cookie.Builder()
                    .name(o.getString("name"))
                    .value(o.getString("value"))
                    .domain(o.getString("domain"))
                    .path(o.optString("path", "/"))
                    .expiresAt(o.optLong("expiresAt", Long.MAX_VALUE))
                if (o.optBoolean("secure", true)) b.secure()
                if (o.optBoolean("httpOnly", false)) b.httpOnly()
                val cookie = b.build()
                map[cookie.name] = cookie
            }
            map
        } catch (_: Exception) {
            emptyMap()
        }
    }
}
