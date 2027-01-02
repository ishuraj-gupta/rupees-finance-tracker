package com.istaron.rupeesfinance.nativeapp.data.local

import android.content.Context
import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.RecurringRuleItem
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.data.model.UserProfile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

data class PendingTransaction(
    val localId: Long,
    val type: String,
    val amount: Double,
    val category: String,
    val date: String,
    val description: String,
)

data class CachedSnapshot(
    val user: UserProfile? = null,
    val stats: DashboardStats = DashboardStats(),
    val transactions: List<TransactionItem> = emptyList(),
    val budgets: List<BudgetItem> = emptyList(),
    val goals: List<SavingsGoalItem> = emptyList(),
    val ious: List<IouItem> = emptyList(),
    val recurringRules: List<RecurringRuleItem> = emptyList(),
)

class LocalCacheStore(context: Context) {
    private val snapshotFile = File(context.filesDir, "rf_offline_snapshot.json")
    private val outboxFile = File(context.filesDir, "rf_pending_outbox.json")

    @Synchronized
    fun saveSnapshot(snapshot: CachedSnapshot) {
        runCatching {
            val root = JSONObject().apply {
                snapshot.user?.let { u ->
                    put("user", JSONObject().apply {
                        put("username", u.username)
                        put("email", u.email)
                        put("planId", u.planId)
                        put("isAdmin", u.isAdmin)
                    })
                }
                put("stats", JSONObject().apply {
                    put("income", snapshot.stats.income)
                    put("expense", snapshot.stats.expense)
                    put("savings", snapshot.stats.savings)
                    put("transactionCount", snapshot.stats.transactionCount)
                    put("gstPaid", snapshot.stats.gstPaid)
                })
                put("transactions", JSONArray().apply {
                    snapshot.transactions.forEach { t ->
                        put(JSONObject().apply {
                            put("id", t.id)
                            put("type", t.type)
                            put("amount", t.amount)
                            put("category", t.category)
                            put("date", t.date)
                            put("description", t.description)
                        })
                    }
                })
                put("budgets", JSONArray().apply {
                    snapshot.budgets.forEach { b ->
                        put(JSONObject().apply {
                            put("category", b.category)
                            put("limitAmount", b.limitAmount)
                            put("spentAmount", b.spentAmount)
                            put("remainingAmount", b.remainingAmount)
                            put("pct", b.pct)
                        })
                    }
                })
                put("goals", JSONArray().apply {
                    snapshot.goals.forEach { g ->
                        put(JSONObject().apply {
                            put("goalUid", g.goalUid)
                            put("name", g.name)
                            put("targetAmount", g.targetAmount)
                            put("savedAmount", g.savedAmount)
                            put("remainingAmount", g.remainingAmount)
                            put("progressPct", g.progressPct)
                            put("status", g.status)
                            put("targetDate", g.targetDate)
                        })
                    }
                })
                put("ious", JSONArray().apply {
                    snapshot.ious.forEach { i ->
                        put(JSONObject().apply {
                            put("iouUid", i.iouUid)
                            put("direction", i.direction)
                            put("counterpartyName", i.counterpartyName)
                            put("counterpartyEmail", i.counterpartyEmail)
                            put("principalAmount", i.principalAmount)
                            put("totalOutstanding", i.totalOutstanding)
                            put("status", i.status)
                            put("expectedRepaymentDate", i.expectedRepaymentDate)
                        })
                    }
                })
                put("recurringRules", JSONArray().apply {
                    snapshot.recurringRules.forEach { r ->
                        put(JSONObject().apply {
                            put("ruleUid", r.ruleUid)
                            put("type", r.type)
                            put("amount", r.amount)
                            put("category", r.category)
                            put("description", r.description)
                            put("frequency", r.frequency)
                            put("nextRunDate", r.nextRunDate)
                            put("isActive", r.isActive)
                        })
                    }
                })
            }
            snapshotFile.writeText(root.toString())
        }
    }

    @Synchronized
    fun loadSnapshot(): CachedSnapshot {
        if (!snapshotFile.exists()) return CachedSnapshot()
        return runCatching {
            val root = JSONObject(snapshotFile.readText())
            val userObj = root.optJSONObject("user")
            val user = if (userObj != null) {
                UserProfile(
                    username = userObj.optString("username", "User"),
                    email = userObj.optString("email", ""),
                    planId = userObj.optString("planId", "free"),
                    isAdmin = userObj.optBoolean("isAdmin", false),
                )
            } else null

            val st = root.optJSONObject("stats") ?: JSONObject()
            val stats = DashboardStats(
                income = st.optDouble("income", 0.0),
                expense = st.optDouble("expense", 0.0),
                savings = st.optDouble("savings", 0.0),
                transactionCount = st.optInt("transactionCount", 0),
                gstPaid = st.optDouble("gstPaid", 0.0),
            )

            val txArr = root.optJSONArray("transactions") ?: JSONArray()
            val txs = List(txArr.length()) { idx ->
                val o = txArr.getJSONObject(idx)
                TransactionItem(
                    id = o.optInt("id", -(idx + 1)),
                    type = o.optString("type", "expense"),
                    amount = o.optDouble("amount", 0.0),
                    category = o.optString("category", "Other Expenses"),
                    date = o.optString("date", ""),
                    description = o.optString("description", ""),
                )
            }

            val bArr = root.optJSONArray("budgets") ?: JSONArray()
            val budgets = List(bArr.length()) { idx ->
                val o = bArr.getJSONObject(idx)
                BudgetItem(
                    category = o.optString("category", ""),
                    limitAmount = o.optDouble("limitAmount", 0.0),
                    spentAmount = o.optDouble("spentAmount", 0.0),
                    remainingAmount = o.optDouble("remainingAmount", 0.0),
                    pct = o.optDouble("pct", 0.0),
                )
            }

            val gArr = root.optJSONArray("goals") ?: JSONArray()
            val goals = List(gArr.length()) { idx ->
                val o = gArr.getJSONObject(idx)
                SavingsGoalItem(
                    goalUid = o.optString("goalUid", ""),
                    name = o.optString("name", ""),
                    targetAmount = o.optDouble("targetAmount", 0.0),
                    savedAmount = o.optDouble("savedAmount", 0.0),
                    remainingAmount = o.optDouble("remainingAmount", 0.0),
                    progressPct = o.optDouble("progressPct", 0.0),
                    status = o.optString("status", "active"),
                    targetDate = o.optString("targetDate", ""),
                )
            }

            val iArr = root.optJSONArray("ious") ?: JSONArray()
            val ious = List(iArr.length()) { idx ->
                val o = iArr.getJSONObject(idx)
                IouItem(
                    iouUid = o.optString("iouUid", ""),
                    direction = o.optString("direction", "lent"),
                    counterpartyName = o.optString("counterpartyName", ""),
                    counterpartyEmail = o.optString("counterpartyEmail", ""),
                    principalAmount = o.optDouble("principalAmount", 0.0),
                    totalOutstanding = o.optDouble("totalOutstanding", 0.0),
                    status = o.optString("status", "pending_verification"),
                    expectedRepaymentDate = o.optString("expectedRepaymentDate", ""),
                )
            }

            val rArr = root.optJSONArray("recurringRules") ?: JSONArray()
            val rules = List(rArr.length()) { idx ->
                val o = rArr.getJSONObject(idx)
                RecurringRuleItem(
                    ruleUid = o.optString("ruleUid", ""),
                    type = o.optString("type", "expense"),
                    amount = o.optDouble("amount", 0.0),
                    category = o.optString("category", ""),
                    description = o.optString("description", ""),
                    frequency = o.optString("frequency", "monthly"),
                    nextRunDate = o.optString("nextRunDate", ""),
                    isActive = o.optBoolean("isActive", true),
                )
            }

            CachedSnapshot(user, stats, txs, budgets, goals, ious, rules)
        }.getOrDefault(CachedSnapshot())
    }

    @Synchronized
    fun queuePendingTransaction(item: PendingTransaction) {
        val list = loadPendingTransactions().toMutableList()
        list.add(item)
        savePendingTransactions(list)
    }

    @Synchronized
    fun loadPendingTransactions(): List<PendingTransaction> {
        if (!outboxFile.exists()) return emptyList()
        return runCatching {
            val arr = JSONArray(outboxFile.readText())
            List(arr.length()) { i ->
                val o = arr.getJSONObject(i)
                PendingTransaction(
                    localId = o.getLong("localId"),
                    type = o.getString("type"),
                    amount = o.getDouble("amount"),
                    category = o.getString("category"),
                    date = o.getString("date"),
                    description = o.optString("description", ""),
                )
            }
        }.getOrDefault(emptyList())
    }

    @Synchronized
    fun savePendingTransactions(items: List<PendingTransaction>) {
        runCatching {
            val arr = JSONArray()
            items.forEach { p ->
                arr.put(JSONObject().apply {
                    put("localId", p.localId)
                    put("type", p.type)
                    put("amount", p.amount)
                    put("category", p.category)
                    put("date", p.date)
                    put("description", p.description)
                })
            }
            outboxFile.writeText(arr.toString())
        }
    }

    @Synchronized
    fun clearAll() {
        snapshotFile.delete()
        outboxFile.delete()
    }
}
