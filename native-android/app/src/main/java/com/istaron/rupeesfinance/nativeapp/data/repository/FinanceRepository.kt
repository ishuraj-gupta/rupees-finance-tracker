package com.istaron.rupeesfinance.nativeapp.data.repository

import com.istaron.rupeesfinance.nativeapp.data.model.AiPlanItem
import com.istaron.rupeesfinance.nativeapp.data.model.AnalyticsData
import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.data.model.CaptchaChallenge
import com.istaron.rupeesfinance.nativeapp.data.model.CategoryBreakdownItem
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.ImportRowItem
import com.istaron.rupeesfinance.nativeapp.data.model.InvoiceItem
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.LoanEmiResult
import com.istaron.rupeesfinance.nativeapp.data.model.PendingOtpFlow
import com.istaron.rupeesfinance.nativeapp.data.model.PlanCardItem
import com.istaron.rupeesfinance.nativeapp.data.model.RecurringRuleItem
import com.istaron.rupeesfinance.nativeapp.data.model.ReportsSummaryData
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.data.model.SessionDevice
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.data.model.UserProfile
import com.istaron.rupeesfinance.nativeapp.data.remote.FinanceApiClient
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

sealed class RegisterOutcome {
    data class Authenticated(val user: UserProfile) : RegisterOutcome()
    data class NeedsOtp(val flow: PendingOtpFlow) : RegisterOutcome()
}

class FinanceRepository(private val api: FinanceApiClient) {

    fun googleLoginUrl(intent: String = "login"): String {
        return "${api.baseUrl}/api/auth/google/login?client=android&intent=$intent"
    }

    suspend fun checkSession(): Result<UserProfile?> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/auth/me", allowRefresh = false)
            if (code == 200 && json.optString("username", "").isNotBlank()) {
                val ent = json.optJSONObject("entitlements")
                UserProfile(
                    username = json.optString("username", "User"),
                    email = json.optString("email", ""),
                    planId = ent?.optString("plan_id", "free") ?: "free",
                    isAdmin = json.optBoolean("is_admin", false),
                )
            } else {
                api.postJson("/api/auth/refresh", JSONObject(), allowRefresh = false)
                val (code2, json2) = api.getJson("/api/auth/me", allowRefresh = false)
                if (code2 == 200 && json2.optString("username", "").isNotBlank()) {
                    val ent2 = json2.optJSONObject("entitlements")
                    UserProfile(
                        username = json2.optString("username", "User"),
                        email = json2.optString("email", ""),
                        planId = ent2?.optString("plan_id", "free") ?: "free",
                        isAdmin = json2.optBoolean("is_admin", false),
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

    suspend fun isGoogleAuthConfigured(): Boolean = withContext(Dispatchers.IO) {
        runCatching {
            val (_, json) = api.getJson("/api/auth/google/status", allowRefresh = false)
            json.optBoolean("configured", true)
        }.getOrDefault(true)
    }

    suspend fun exchangeGoogleMobileCode(code: String): Result<UserProfile> = withContext(Dispatchers.IO) {
        runCatching {
            val (status, json) = api.postJson(
                "/api/auth/google/mobile-exchange",
                JSONObject().apply { put("code", code) },
                allowRefresh = false,
            )
            if (status in 200..299 && json.optBoolean("success", false)) {
                val ent = json.optJSONObject("entitlements")
                UserProfile(
                    username = json.optString("username", "User"),
                    email = json.optString("email", ""),
                    planId = ent?.optString("plan_id", "free") ?: "free",
                    isAdmin = ent?.optBoolean("is_admin", false) ?: false,
                )
            } else {
                throw IllegalStateException(json.optString("error", "Google Sign-In failed."))
            }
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
                    isAdmin = ent?.optBoolean("is_admin", false) ?: false,
                )
            } else {
                throw IllegalStateException(json.optString("error", "Sign in failed ($code)"))
            }
        }
    }

    suspend fun registerSmart(
        username: String,
        email: String,
        password: String,
        captchaToken: String,
        captchaAnswer: String,
    ): Result<RegisterOutcome> = withContext(Dispatchers.IO) {
        runCatching {
            // Try register-start first so Email OTP verification works seamlessly when required
            val startPayload = JSONObject().apply {
                put("username", username.trim())
                put("email", email.trim())
                put("password", password)
                put("captcha_token", captchaToken)
                put("captcha_answer", captchaAnswer.trim())
            }
            val (code, json) = api.postJson("/api/auth/register/start", startPayload, allowRefresh = false)
            if (code in 200..299 && json.optBoolean("success", false)) {
                val flowToken = json.optString("flow_token", "")
                val challengeId = json.optString("challenge_id", "")
                if (flowToken.isNotBlank() && challengeId.isNotBlank()) {
                    return@runCatching RegisterOutcome.NeedsOtp(
                        PendingOtpFlow(
                            challengeId = challengeId,
                            flowToken = flowToken,
                            maskedTarget = json.optString("masked_target", email.trim()),
                            email = email.trim(),
                            message = json.optString("message", "Enter the 6-digit OTP sent to your email."),
                        ),
                    )
                }
                val ent = json.optJSONObject("entitlements")
                RegisterOutcome.Authenticated(
                    UserProfile(
                        username = json.optString("username", username.trim()),
                        email = email.trim(),
                        planId = ent?.optString("plan_id", "free") ?: "free",
                    ),
                )
            } else if (code == 404 || json.optString("code") == "OTP_NOT_CONFIGURED") {
                val (c2, j2) = api.postJson("/api/register", startPayload, allowRefresh = false)
                if (c2 in 200..299 && j2.optBoolean("success", false)) {
                    val ent2 = j2.optJSONObject("entitlements")
                    RegisterOutcome.Authenticated(
                        UserProfile(
                            username = j2.optString("username", username.trim()),
                            email = email.trim(),
                            planId = ent2?.optString("plan_id", "free") ?: "free",
                        ),
                    )
                } else {
                    throw IllegalStateException(j2.optString("error", "Registration failed ($c2)"))
                }
            } else {
                throw IllegalStateException(json.optString("error", "Registration failed ($code)"))
            }
        }
    }

    suspend fun verifyRegisterOtp(flow: PendingOtpFlow, otp: String): Result<UserProfile> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("challenge_id", flow.challengeId)
                put("flow_token", flow.flowToken)
                put("otp", otp.trim())
            }
            val (code, json) = api.postJson("/api/auth/register/verify-email", payload, allowRefresh = false)
            if (code in 200..299 && json.optBoolean("success", false)) {
                UserProfile(
                    username = json.optString("username", "User"),
                    email = flow.email,
                    planId = "free",
                )
            } else {
                throw IllegalStateException(json.optString("error", "Invalid verification code."))
            }
        }
    }

    suspend fun resendOtp(flowToken: String): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.postJson(
                "/api/auth/otp/resend",
                JSONObject().apply { put("flow_token", flowToken) },
                allowRefresh = false,
            )
            if (code in 200..299 && json.optBoolean("success", false)) {
                json.optString("message", "Verification code resent.")
            } else {
                throw IllegalStateException(json.optString("error", "Could not resend code."))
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

    suspend fun fetchTransactions(limit: Int = 150): Result<List<TransactionItem>> = withContext(Dispatchers.IO) {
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
        clientRequestId: String? = null,
    ): Result<Unit> =
        withContext(Dispatchers.IO) {
            runCatching {
                val payload = JSONObject().apply {
                    put("type", type)
                    put("amount", amount)
                    put("category", category)
                    put("date", date)
                    put("description", description)
                    if (!clientRequestId.isNullOrBlank()) put("client_request_id", clientRequestId)
                }
                val (code, json) = api.postJson("/api/transaction", payload)
                if (code !in 200..299 || !json.optBoolean("success", false)) {
                    throw IllegalStateException(json.optString("error", "Failed to save transaction"))
                }
            }
        }

    suspend fun updateTransaction(id: Int, type: String, amount: Double, category: String, date: String, description: String): Result<Unit> =
        withContext(Dispatchers.IO) {
            runCatching {
                val payload = JSONObject().apply {
                    put("type", type)
                    put("amount", amount)
                    put("category", category)
                    put("date", date)
                    put("description", description)
                }
                val (code, json) = api.putJson("/api/transaction/$id", payload)
                if (code !in 200..299 || !json.optBoolean("success", false)) {
                    throw IllegalStateException(json.optString("error", "Failed to update transaction"))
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

    suspend fun previewStatementImport(fileName: String, bytes: ByteArray): Result<List<ImportRowItem>> =
        withContext(Dispatchers.IO) {
            runCatching {
                val (code, json) = api.postMultipartFile("/api/transactions/import/preview", fileName, bytes)
                if (code !in 200..299 || !json.optBoolean("success", false)) {
                    throw IllegalStateException(json.optString("error", "Could not read statement file."))
                }
                val arr = json.optJSONArray("rows") ?: return@runCatching emptyList()
                buildList {
                    for (i in 0 until arr.length()) {
                        val o = arr.getJSONObject(i)
                        val dup = o.optBoolean("is_duplicate", false)
                        add(
                            ImportRowItem(
                                date = o.optString("date", ""),
                                description = o.optString("description", ""),
                                type = o.optString("type", "expense"),
                                amount = o.optDouble("amount", 0.0),
                                category = o.optString("category", "Other Expenses"),
                                isDuplicate = dup,
                                clientRequestId = o.optString("client_request_id", ""),
                                selected = !dup,
                            ),
                        )
                    }
                }
            }
        }

    suspend fun commitStatementImport(rows: List<ImportRowItem>): Result<Int> = withContext(Dispatchers.IO) {
        runCatching {
            val arr = JSONArray()
            rows.filter { it.selected }.forEach { r ->
                arr.put(
                    JSONObject().apply {
                        put("date", r.date)
                        put("description", r.description)
                        put("type", r.type)
                        put("amount", r.amount)
                        put("category", r.category)
                        put("client_request_id", r.clientRequestId)
                    },
                )
            }
            val (code, json) = api.postJson("/api/transactions/import/commit", JSONObject().apply { put("transactions", arr) })
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Statement import failed."))
            }
            json.optInt("imported_count", 0)
        }
    }

    suspend fun fetchAnalytics(period: String, includeFuture: Boolean): Result<AnalyticsData> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/daily?period=$period&include_future=${if (includeFuture) "true" else "false"}")
            if (code !in 200..299) throw IllegalStateException(json.optString("error", "Failed to load analytics"))
            val datesArr = json.optJSONArray("dates") ?: JSONArray()
            val balArr = json.optJSONArray("balances") ?: JSONArray()
            val projArr = json.optJSONArray("projected_balances") ?: JSONArray()
            val breakdownArr = json.optJSONArray("category_breakdown") ?: JSONArray()
            val sum = json.optJSONObject("summary") ?: JSONObject()

            AnalyticsData(
                period = period,
                dates = List(datesArr.length()) { i -> datesArr.optString(i, "") },
                balances = List(balArr.length()) { i -> balArr.optDouble(i, 0.0) },
                projectedBalances = List(projArr.length()) { i -> if (projArr.isNull(i)) null else projArr.optDouble(i) },
                periodIncome = sum.optDouble("period_income", 0.0),
                periodExpense = sum.optDouble("period_expense", 0.0),
                avgDailySpend = sum.optDouble("avg_daily_spend", 0.0),
                endingBalance = sum.optDouble("ending_balance", 0.0),
                categoryBreakdown = List(breakdownArr.length()) { i ->
                    val o = breakdownArr.getJSONObject(i)
                    CategoryBreakdownItem(
                        category = o.optString("category", "Other"),
                        amount = o.optDouble("amount", 0.0),
                        pct = o.optDouble("pct", 0.0),
                    )
                },
            )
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
                        remainingAmount = c.optDouble("remaining", 0.0),
                        pct = c.optDouble("percentage", 0.0),
                    ),
                )
            }
            list
        }
    }

    suspend fun updateBudgetCategory(month: String, category: String, limit: Double): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("month_year", month)
                put("category", category)
                put("limit", limit)
            }
            val (code, json) = api.postJson("/api/budget/category", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not update category limit"))
            }
        }
    }

    suspend fun createQuickBudget(month: String, income: Double, savingsTargetPct: Int): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val sugPayload = JSONObject().apply {
                put("income", income)
                put("savings_target", savingsTargetPct)
            }
            val (sc, sj) = api.postJson("/api/budget/suggestions", sugPayload)
            if (sc !in 200..299 || !sj.optBoolean("success", false)) {
                throw IllegalStateException(sj.optString("error", "Could not compute budget plan"))
            }
            val suggestions = sj.optJSONObject("suggestions") ?: JSONObject()
            val createPayload = JSONObject().apply {
                put("month_year", month)
                put("category_budgets", suggestions)
            }
            val (cc, cj) = api.postJson("/api/budget/create", createPayload)
            if (cc !in 200..299 || !cj.optBoolean("success", false)) {
                throw IllegalStateException(cj.optString("error", "Could not save budget plan"))
            }
        }
    }

    suspend fun fetchAiPlans(): Result<List<AiPlanItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/ai/budget/plans")
            if (code == 403 || code !in 200..299) return@runCatching emptyList()
            val arr = json.optJSONArray("plans") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    val pObj = o.optJSONObject("plan") ?: JSONObject()
                    val allocObj = pObj.optJSONObject("category_allocations") ?: JSONObject()
                    val allocMap = LinkedHashMap<String, Double>()
                    val keys = allocObj.keys()
                    while (keys.hasNext()) {
                        val k = keys.next()
                        allocMap[k] = allocObj.optDouble(k, 0.0)
                    }
                    add(
                        AiPlanItem(
                            planUid = o.optString("plan_uid", ""),
                            monthYear = o.optString("month_year", ""),
                            monthlyIncome = o.optDouble("monthly_income", 0.0),
                            savingsTargetPercent = o.optDouble("savings_target_percent", 20.0),
                            summary = pObj.optString("summary", "AI Budget Plan"),
                            allocations = allocMap,
                        ),
                    )
                }
            }
        }
    }

    suspend fun generateAiBudget(monthlyIncome: Double, fixedExp: Double, varExp: Double, savingsTargetPct: Double, goalText: String): Result<AiPlanItem> =
        withContext(Dispatchers.IO) {
            runCatching {
                val payload = JSONObject().apply {
                    put("period_type", "monthly")
                    put("monthly_income", monthlyIncome)
                    put("fixed_expenses", fixedExp)
                    put("variable_expenses", varExp)
                    put("savings_target", savingsTargetPct)
                    put("financial_goals", goalText.ifBlank { "Emergency fund" })
                }
                val (code, json) = api.postJson("/api/ai/budget/generate", payload)
                if (code !in 200..299 || !json.optBoolean("success", false)) {
                    throw IllegalStateException(json.optString("error", "AI Planner unavailable or requires Pro/Premium plan."))
                }
                val pObj = json.optJSONObject("plan") ?: JSONObject()
                AiPlanItem(
                    planUid = json.optString("plan_uid", ""),
                    monthYear = json.optString("month_year", ""),
                    monthlyIncome = monthlyIncome,
                    savingsTargetPercent = savingsTargetPct,
                    summary = pObj.optString("summary", "AI Plan Generated"),
                )
            }
        }

    suspend fun applyAiBudget(planUid: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.postJson("/api/ai/budget/plans/$planUid/apply", JSONObject())
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not apply AI plan"))
            }
        }
    }

    suspend fun fetchRecurringRules(): Result<List<RecurringRuleItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/transactions/recurring")
            if (code !in 200..299 || !json.optBoolean("success", false)) return@runCatching emptyList()
            val arr = json.optJSONArray("rules") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        RecurringRuleItem(
                            ruleUid = o.optString("rule_uid", ""),
                            type = o.optString("type", "expense"),
                            amount = o.optDouble("amount", 0.0),
                            category = o.optString("category", ""),
                            description = o.optString("description", ""),
                            frequency = o.optString("frequency", "monthly"),
                            nextRunDate = o.optString("next_run_date", ""),
                            isActive = o.optBoolean("is_active", true),
                        ),
                    )
                }
            }
        }
    }

    suspend fun createRecurringRule(type: String, amount: Double, category: String, description: String, frequency: String): Result<Unit> =
        withContext(Dispatchers.IO) {
            runCatching {
                val payload = JSONObject().apply {
                    put("type", type)
                    put("amount", amount)
                    put("category", category)
                    put("description", description)
                    put("frequency", frequency)
                }
                val (code, json) = api.postJson("/api/transactions/recurring", payload)
                if (code !in 200..299 || !json.optBoolean("success", false)) {
                    throw IllegalStateException(json.optString("error", "Could not create recurring schedule"))
                }
            }
        }

    suspend fun toggleRecurringRule(ruleUid: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.postJson("/api/transactions/recurring/$ruleUid/toggle", JSONObject())
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not toggle schedule"))
            }
        }
    }

    suspend fun deleteRecurringRule(ruleUid: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.deleteJson("/api/transactions/recurring/$ruleUid")
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not delete schedule"))
            }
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

    suspend fun addGoalEntry(goalUid: String, amount: Double, entryType: String = "contribution"): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("entry_type", entryType)
                put("amount", amount)
                put("source", "UPI")
            }
            val (code, json) = api.postJson("/api/savings/goals/$goalUid/entries", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Savings entry failed"))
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
                            counterpartyEmail = o.optString("counterparty_email", ""),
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

    suspend fun createIou(direction: String, name: String, email: String, amount: Double, repaymentDate: String?): Result<Unit> =
        withContext(Dispatchers.IO) {
            runCatching {
                val payload = JSONObject().apply {
                    put("direction", direction)
                    put("counterparty_name", name.trim())
                    put("counterparty_email", email.trim())
                    put("principal_amount", amount)
                    if (!repaymentDate.isNullOrBlank()) put("expected_repayment_date", repaymentDate.trim())
                }
                val (code, json) = api.postJson("/api/iou/transactions", payload)
                if (code !in 200..299 || !json.optBoolean("success", false)) {
                    throw IllegalStateException(json.optString("error", "Could not create IOU"))
                }
            }
        }

    suspend fun addIouRepayment(iouUid: String, amount: Double): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("amount", amount)
                put("payment_method", "UPI")
            }
            val (code, json) = api.postJson("/api/iou/transactions/$iouUid/repayments", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not record repayment"))
            }
        }
    }

    suspend fun resendIouVerification(iouUid: String): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.postJson("/api/iou/transactions/$iouUid/resend-verification", JSONObject())
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not resend verification email"))
            }
            json.optString("message", "Verification email sent.")
        }
    }

    suspend fun calculateEmi(principal: Double, rate: Double, years: Int): Result<LoanEmiResult> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("principal", principal)
                put("annual_rate", rate)
                put("tenure_years", years)
            }
            val (code, json) = api.postJson("/api/loan/calculate-emi", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Invalid loan inputs"))
            }
            val d = json.optJSONObject("details") ?: JSONObject()
            val tb = d.optJSONObject("tax_benefits") ?: JSONObject()
            LoanEmiResult(
                emi = d.optDouble("emi", json.optDouble("emi", 0.0)),
                totalPayment = d.optDouble("total_payment", 0.0),
                totalInterest = d.optDouble("total_interest", 0.0),
                principal = d.optDouble("principal", principal),
                sec24Benefit = tb.optDouble("section_24", 0.0),
                sec80cBenefit = tb.optDouble("section_80c", 0.0),
            )
        }
    }

    suspend fun convertCurrency(amount: Double, from: String, to: String): Result<Pair<Double, Double>> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("amount", amount)
                put("from_currency", from)
                put("to_currency", to)
            }
            val (code, json) = api.postJson("/api/currency/convert", payload)
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Currency conversion failed"))
            }
            val conv = json.optJSONObject("converted") ?: JSONObject()
            conv.optDouble("amount", 0.0) to json.optDouble("rate", 0.0)
        }
    }

    suspend fun fetchReportsSummary(fy: String = "all"): Result<ReportsSummaryData> = withContext(Dispatchers.IO) {
        runCatching {
            val q = if (fy.isNotBlank() && fy != "all") "?fy=$fy" else ""
            val (code, json) = api.getJson("/api/reports/summary$q")
            if (code !in 200..299) throw IllegalStateException(json.optString("error", "Reports unavailable"))
            val stats = json.optJSONObject("stats") ?: JSONObject()
            val totals = stats.optJSONObject("totals") ?: JSONObject()
            val fysArr = json.optJSONArray("available_fys") ?: JSONArray()
            val gstArr = json.optJSONArray("gst_breakdown") ?: JSONArray()
            ReportsSummaryData(
                selectedFy = json.optString("selected_fy", fy),
                availableFys = List(fysArr.length()) { i -> fysArr.optString(i, "") },
                income = totals.optDouble("income", 0.0),
                expense = totals.optDouble("expense", 0.0),
                savings = totals.optDouble("savings", 0.0),
                gstPaid = totals.optDouble("gst_paid", 0.0),
                gstBreakdown = List(gstArr.length()) { i ->
                    val o = gstArr.getJSONObject(i)
                    o.optString("category", "") to o.optDouble("gst_amount", 0.0)
                },
            )
        }
    }

    suspend fun fetchPlans(): Result<List<PlanCardItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/plans", allowRefresh = false)
            if (code !in 200..299) return@runCatching emptyList()
            val arr = json.optJSONArray("plans") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        PlanCardItem(
                            id = o.optString("id", ""),
                            name = o.optString("name", ""),
                            priceUsd = o.optInt("price_usd", 0),
                            description = o.optString("description", ""),
                        ),
                    )
                }
            }
        }
    }

    suspend fun fetchBillingHistory(): Result<List<InvoiceItem>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/subscription/billing-history")
            if (code !in 200..299 || !json.optBoolean("success", false)) return@runCatching emptyList()
            val arr = json.optJSONArray("invoices") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        InvoiceItem(
                            invoiceNumber = o.optString("invoice_number", ""),
                            planId = o.optString("plan_id", ""),
                            provider = o.optString("provider", ""),
                            status = o.optString("status", ""),
                            currency = o.optString("currency", "INR"),
                            amount = o.optDouble("amount", 0.0),
                        ),
                    )
                }
            }
        }
    }

    suspend fun validatePromoCode(code: String, currency: String): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            val cleanCode = code.trim().uppercase()
            var plan = "pro"
            var res = api.postJson("/api/subscription/validate-promo", JSONObject().apply {
                put("code", cleanCode); put("plan_id", "pro"); put("currency", currency)
            })
            if ((!res.second.optBoolean("success", false)) && res.second.optString("code") == "PROMO_PLAN_NOT_ELIGIBLE") {
                plan = "premium"
                res = api.postJson("/api/subscription/validate-promo", JSONObject().apply {
                    put("code", cleanCode); put("plan_id", "premium"); put("currency", currency)
                })
            }
            val (st, j) = res
            if (st in 200..299 && j.optBoolean("success", false)) {
                val sym = if (currency == "USD") "$" else "₹"
                val net = j.optLong("net_amount_cents", 0L) / 100.0
                val saved = j.optLong("discount_cents", 0L) / 100.0
                "$cleanCode valid for ${plan.uppercase()} — Pay $sym${"%.2f".format(net)} (saved $sym${"%.2f".format(saved)})"
            } else {
                throw IllegalStateException(j.optString("error", "Invalid promo code."))
            }
        }
    }

    suspend fun activateFreePlan(): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.postJson("/api/subscription/activate-free", JSONObject())
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not activate Free plan"))
            }
        }
    }

    suspend fun createCheckoutUrl(planId: String, provider: String, promoCode: String): Result<String> = withContext(Dispatchers.IO) {
        runCatching {
            val payload = JSONObject().apply {
                put("plan_id", planId)
                put("provider", provider)
                put("promo_code", promoCode.trim().uppercase())
            }
            val (code, json) = api.postJson("/api/subscription/checkout", payload)
            if (code in 200..299 && json.optBoolean("success", false)) {
                val url = json.optString("checkout_url", "")
                url.ifBlank { "Checkout created (${json.optString("order_id", json.optString("payment_uid", "OK"))})" }
            } else {
                throw IllegalStateException(json.optString("error", "Gateway configuration needed on server."))
            }
        }
    }

    suspend fun fetchSessions(): Result<List<SessionDevice>> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.getJson("/api/auth/sessions")
            if (code !in 200..299 || !json.optBoolean("success", false)) return@runCatching emptyList()
            val arr = json.optJSONArray("sessions") ?: return@runCatching emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        SessionDevice(
                            sessionUid = o.optString("session_uid", ""),
                            deviceInfo = o.optString("device_info", "Session"),
                            ipAddress = o.optString("ip_address", ""),
                            isCurrent = o.optBoolean("current", false),
                            lastSeenAt = o.optString("last_seen_at", ""),
                        ),
                    )
                }
            }
        }
    }

    suspend fun revokeSession(sessionUid: String): Result<Unit> = withContext(Dispatchers.IO) {
        runCatching {
            val (code, json) = api.postJson("/api/auth/sessions/$sessionUid/revoke", JSONObject())
            if (code !in 200..299 || !json.optBoolean("success", false)) {
                throw IllegalStateException(json.optString("error", "Could not revoke session"))
            }
        }
    }
}
