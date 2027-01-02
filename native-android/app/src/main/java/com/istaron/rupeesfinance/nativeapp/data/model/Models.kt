package com.istaron.rupeesfinance.nativeapp.data.model

data class UserProfile(
    val username: String,
    val email: String,
    val planId: String = "free",
    val isAdmin: Boolean = false,
)

data class CaptchaChallenge(
    val enabled: Boolean,
    val mode: String = "svg",
    val captchaToken: String = "",
    val svgDataUri: String = "",
)

data class PendingOtpFlow(
    val challengeId: String,
    val flowToken: String,
    val maskedTarget: String,
    val email: String,
    val message: String,
)

data class DashboardStats(
    val income: Double = 0.0,
    val expense: Double = 0.0,
    val savings: Double = 0.0,
    val transactionCount: Int = 0,
    val gstPaid: Double = 0.0,
)

data class TransactionItem(
    val id: Int,
    val type: String,
    val amount: Double,
    val category: String,
    val date: String,
    val description: String,
)

data class ImportRowItem(
    val date: String,
    val description: String,
    val type: String,
    val amount: Double,
    val category: String,
    val isDuplicate: Boolean,
    val clientRequestId: String,
    val selected: Boolean = !isDuplicate,
)

data class CategoryBreakdownItem(
    val category: String,
    val amount: Double,
    val pct: Double,
)

data class AnalyticsData(
    val period: String = "monthly",
    val dates: List<String> = emptyList(),
    val balances: List<Double> = emptyList(),
    val projectedBalances: List<Double?> = emptyList(),
    val periodIncome: Double = 0.0,
    val periodExpense: Double = 0.0,
    val avgDailySpend: Double = 0.0,
    val endingBalance: Double = 0.0,
    val categoryBreakdown: List<CategoryBreakdownItem> = emptyList(),
)

data class BudgetItem(
    val category: String,
    val limitAmount: Double,
    val spentAmount: Double,
    val remainingAmount: Double,
    val pct: Double,
)

data class SavingsGoalItem(
    val goalUid: String,
    val name: String,
    val targetAmount: Double,
    val savedAmount: Double,
    val remainingAmount: Double,
    val progressPct: Double,
    val status: String,
    val targetDate: String,
)

data class IouItem(
    val iouUid: String,
    val direction: String,
    val counterpartyName: String,
    val counterpartyEmail: String,
    val principalAmount: Double,
    val totalOutstanding: Double,
    val status: String,
    val expectedRepaymentDate: String,
)

data class RecurringRuleItem(
    val ruleUid: String,
    val type: String,
    val amount: Double,
    val category: String,
    val description: String,
    val frequency: String,
    val nextRunDate: String,
    val isActive: Boolean,
)

data class AiPlanItem(
    val planUid: String,
    val monthYear: String,
    val monthlyIncome: Double,
    val savingsTargetPercent: Double,
    val summary: String,
    val allocations: Map<String, Double> = emptyMap(),
)

data class LoanEmiResult(
    val emi: Double = 0.0,
    val totalPayment: Double = 0.0,
    val totalInterest: Double = 0.0,
    val principal: Double = 0.0,
    val sec24Benefit: Double = 0.0,
    val sec80cBenefit: Double = 0.0,
)

data class ReportsSummaryData(
    val selectedFy: String = "all",
    val availableFys: List<String> = emptyList(),
    val income: Double = 0.0,
    val expense: Double = 0.0,
    val savings: Double = 0.0,
    val gstPaid: Double = 0.0,
    val gstBreakdown: List<Pair<String, Double>> = emptyList(),
)

data class PlanCardItem(
    val id: String,
    val name: String,
    val priceUsd: Int,
    val description: String,
)

data class InvoiceItem(
    val invoiceNumber: String,
    val planId: String,
    val provider: String,
    val status: String,
    val currency: String,
    val amount: Double,
)

data class SessionDevice(
    val sessionUid: String,
    val deviceInfo: String,
    val ipAddress: String,
    val isCurrent: Boolean,
    val lastSeenAt: String,
)
