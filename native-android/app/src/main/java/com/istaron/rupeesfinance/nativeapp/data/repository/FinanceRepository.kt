package com.istaron.rupeesfinance.nativeapp.data.repository

import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.data.model.CaptchaChallenge
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.data.model.UserProfile
import com.istaron.rupeesfinance.nativeapp.data.remote.FinanceApiClient
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

class FinanceRepository(private val api: FinanceApiClient) {

    suspend fun checkSession(): Result<UserProfile?> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/auth/me", allowRefresh = false)
            if (code == 200 && json.optString("username", "").isNotBlank()) {
                val ent = json.optJSONObject("entitlements")
                UserProfile(
                    username = json.optString("username", "User"),
                    email = json.optString("email", ""),
                    planId = ent?.optString("plan_id", "free") ?: "free",
                )
            } else {
                // Attempt silent refresh if refresh cookie exists
                val (_, _) = api.postJson("/api/auth/refresh", JSONObject(), allowRefresh = false)
                val (code2, json2) = api.getJson("/api/auth/me", allowRefresh = false)
                if (code2 == 200 && json2.optString("username", "").isNotBlank()) {
                    val ent2 = json2.optJSONObject("entitlements")
                    UserProfile(
                        username = json2.optString("username", "User"),
                        email = json2.optString("email", ""),
                        planId = ent2?.optString("plan_id", "free") ?: "free",
                    )
                } else {
                    null
                }
            }
        }
    }

    suspend fun fetchCaptcha(): Result<CaptchaChallenge> = withContext(Dispatchers.IO) {
        runCatching {
            val (_, json) = api.getJson("/api/auth/captcha", allowRefresh = false)
            CaptchaChallenge(
                enabled = json.optBoolean("enabled", true),
                mode = json.optString("mode", "svg"),
                captchaToken = json.optString("captcha_token", ""),
                svgDataUri = json.optString("svg_data_uri", ""),
            )
        }
    }

    suspend fun login(
        identifier: String,
        password: String,
        captchaToken: String,
        captchaAnswer: String,
    ): Result<UserProfile> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("username", identifier.trim())
                put("password", password)
                put("remember_me", true)
                put("captcha_token", captchaToken)
                put("captcha_answer", captchaAnswer.trim())
            }
            val (code, json) = api.postJson("/api/login", payload, allowRefresh = false)
            if (code in 200..299 && json.optBoolean("success", false)) {
                val ent = json.optJSONObject("entitlements")
                UserProfile(
                    username = json.optString("username", identifier.trim()),
                    email = json.optString("email", ""),
                    planId = ent?.optString("plan_id", "free") ?: "free",
                )
            } else {
                throw IllegalStateException(json.optString("error", "Sign in failed ($code)"))
            }
        }
    }

    suspend fun register(
        username: String,
        email: String,
        password: String,
        captchaToken: String,
        captchaAnswer: String,
    ): Result<UserProfile> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("username", username.trim())
                put("email", email.trim())
                put("password", password)
                put("captcha_token", captchaToken)
                put("captcha_answer", captchaAnswer.trim())
            }
            val (code, json) = api.postJson("/api/register", payload, allowRefresh = false)
            if (code in 200..299 && json.optBoolean("success", false)) {
                val ent = json.optJSONObject("entitlements")
                UserProfile(
                    username = json.optString("username", username.trim()),
                    email = json.optString("email", email.trim()),
                    planId = ent?.optString("plan_id", "free") ?: "free",
                )
            } else {
                throw IllegalStateException(json.optString("error", "Registration failed ($code)"))
            }
        }
    }

    suspend fun logout() = withContext(Dispatchers.IO) {
        runCatching { api.postJson("/api/logout", JSONObject(), allowRefresh = false) }
        api.cookieJar.clear()
    }

    suspend fun fetchStats(): Result<DashboardStats> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/stats")
            if (code !in 200..299) throw IllegalStateException(json.optString("error", "Failed to load stats"))
            val totals = json.optJSONObject("totals") ?: JSONObject()
            DashboardStats(
                income = totals.optDouble("income", 0.0),
                expense = totals.optDouble("expense", 0.0),
                savings = totals.optDouble("savings", 0.0),
                transactionCount = json.optInt("count", 0),
                gstPaid = totals.optDouble("gst_paid", 0.0),
            )
        }
    }

    suspend fun fetchTransactions(limit: Int = 100): Result<List<TransactionItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/transactions?limit=$limit")
            if (code !in 200..299) throw IllegalStateException(json.optString("error", "Failed to load transactions"))
            val arr = json.optJSONArray("transactions") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        TransactionItem(
                            id = o.getInt("id"),
                            type = o.optString("type", "expense"),
                            amount = o.optDouble("amount", 0.0),
                            category = o.optString("category", "Other Expenses"),
                            date = o.optString("date", ""),
                            description = o.optString("description", ""),
                        ),
                    )
                }
            }
        }
    }

    suspend fun addTransaction(
        type: String,
        amount: Double,
        category: String,
        date: String,
        description: String,
    ): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("type", type)
                put("amount", amount)
                put("category", category)
                put("date", date)
                put("description", description)
            }
            val (code, json) = api.postJson("/api/transaction", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Failed to save transaction"))
            }
        }
    }

    suspend fun deleteTransaction(id: Int): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.deleteJson("/api/transaction/$id")
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Failed to delete transaction"))
            }
        }
    }

    suspend fun fetchBudgets(month: String): Result<List<BudgetItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/budget/progress/$month")
            if (code !in 200..299 || !json.optBoolean("success", false)) return@runCatching emptyList()
            val progress = json.optJSONObject("progress") ?: return@runCatching emptyList()
            val cats = progress.optJSONObject("category_progress") ?: return@runCatching emptyList()
            val list = mutableListOf<BudgetItem>()
            val keys = cats.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val c = cats.optJSONObject(k) ?: continue
                list.add(
                    BudgetItem(
                        category = k,
                        limitAmount = c.optDouble("budget", 0.0),
                        spentAmount = c.optDouble("actual", 0.0),
                        pct = c.optDouble("percentage", 0.0),
                    ),
                )
            }
            list
        }
    }

    suspend fun fetchSavingsGoals(): Result<List<SavingsGoalItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/savings/goals")
            if (code !in 200..299 || !json.optBoolean("success", false)) return@runCatching emptyList()
            val arr = json.optJSONArray("goals") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        SavingsGoalItem(
                            goalUid = o.optString("goal_uid", ""),
                            name = o.optString("name", "Goal"),
                            targetAmount = o.optDouble("target_amount", 0.0),
                            savedAmount = o.optDouble("current_amount", 0.0),
                            remainingAmount = o.optDouble("remaining_amount", 0.0),
                            progressPct = o.optDouble("progress_pct", 0.0),
                            status = o.optString("effective_status", o.optString("status", "active")),
                            targetDate = o.optString("target_date", ""),
                        ),
                    )
                }
            }
        }
    }

    suspend fun createSavingsGoal(name: String, targetAmount: Double, targetDate: String?): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("name", name.trim())
                put("target_amount", targetAmount)
                if (!targetDate.isNullOrBlank()) put("target_date", targetDate.trim())
            }
            val (code, json) = api.postJson("/api/savings/goals", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not create savings goal"))
            }
        }
    }

    suspend fun contributeToGoal(goalUid: String, amount: Double): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("entry_type", "contribution")
                put("amount", amount)
                put("source", "UPI")
            }
            val (code, json) = api.postJson("/api/savings/goals/$goalUid/entries", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Contribution failed"))
            }
        }
    }

    suspend fun fetchIous(): Result<List<IouItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/iou/transactions?filter=all")
            if (code !in 200..299 || !json.optBoolean("success", false)) return@runCatching emptyList()
            val arr = json.optJSONArray("transactions") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        IouItem(
                            iouUid = o.optString("iou_uid", ""),
                            direction = o.optString("direction", "lent"),
                            counterpartyName = o.optString("counterparty_name", ""),
                            principalAmount = o.optDouble("principal_amount", 0.0),
                            totalOutstanding = o.optDouble("total_outstanding", 0.0),
                            status = o.optString("status", "pending_verification"),
                            expectedRepaymentDate = o.optString("expected_repayment_date", ""),
                        ),
                    )
                }
            }
        }
    }
}
