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
            val (code, json) = api.getJson("/api/auth/me")
            if (code == 200 && json.optBoolean("authenticated", false)) {
                val u = json.optJSONObject("user") ?: JSONObject()
                api.setCsrfToken(u.optString("csrf_token", json.optString("csrf_token", "")))
                val ent = json.optJSONObject("entitlements")
                UserProfile(
                    username = u.optString("username", "User"),
                    email = u.optString("email", ""),
                    planId = ent?.optString("plan_id", "free") ?: "free",
                )
            } else {
                null
            }
        }
    }

    suspend fun fetchCaptcha(): Result<CaptchaChallenge> = withContext(Dispatchers.IO) {
        runCatching {
            val (_, json) = api.getJson("/api/auth/captcha")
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
            val (code, json) = api.postJson("/api/login", payload)
            if (code in 200..299 && json.optBoolean("success", false)) {
                val u = json.optJSONObject("user") ?: JSONObject()
                UserProfile(
                    username = u.optString("username", identifier),
                    email = u.optString("email", ""),
                    planId = u.optString("plan_id", "free"),
                )
            } else {
                throw IllegalStateException(json.optString("error", "Sign in failed ($code)"))
            }
        }
    }

    suspend fun logout() = withContext(Dispatchers.IO) {
        runCatching { api.postJson("/api/logout", JSONObject()) }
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
                            category = o.optString("category", "Other"),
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
            val (code, json) = api.getJson("/api/budgets?month=$month")
            if (code !in 200..299) return@runCatching emptyList()
            val progress = json.optJSONObject("progress") ?: return@runCatching emptyList()
            val cats = progress.optJSONObject("categories") ?: return@runCatching emptyList()
            val list = mutableListOf<BudgetItem>()
            val keys = cats.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                val c = cats.optJSONObject(k) ?: continue
                list.add(
                    BudgetItem(
                        category = k,
                        limitAmount = c.optDouble("budget", 0.0),
                        spentAmount = c.optDouble("spent", 0.0),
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
            if (code !in 200..299) return@runCatching emptyList()
            val arr = json.optJSONArray("goals") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        SavingsGoalItem(
                            goalUid = o.optString("goal_uid", ""),
                            name = o.optString("name", "Goal"),
                            targetAmount = o.optDouble("target_amount", 0.0),
                            savedAmount = o.optDouble("current_saved_amount", 0.0),
                            remainingAmount = o.optDouble("remaining_amount", 0.0),
                            progressPct = o.optDouble("progress_percentage", 0.0),
                            status = o.optString("status", "active"),
                            targetDate = o.optString("target_date", ""),
                        ),
                    )
                }
            }
        }
    }

    suspend fun contributeToGoal(goalUid: String, amount: Double): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("amount", amount)
                put("payment_source", "UPI")
            }
            val (code, json) = api.postJson("/api/savings/goals/$goalUid/contribute", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Contribution failed"))
            }
        }
    }

    suspend fun fetchIous(): Result<List<IouItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/iou/transactions?filter=all")
            if (code !in 200..299) return@runCatching emptyList()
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
