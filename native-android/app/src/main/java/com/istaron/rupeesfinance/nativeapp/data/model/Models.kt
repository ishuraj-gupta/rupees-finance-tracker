package com.istaron.rupeesfinance.nativeapp.data.model

data class UserProfile(
    val username: String,
    val email: String,
    val planId: String = "free",
)

data class CaptchaChallenge(
    val enabled: Boolean,
    val mode: String = "svg",
    val captchaToken: String = "",
    val svgDataUri: String = "",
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

data class BudgetItem(
    val category: String,
    val limitAmount: Double,
    val spentAmount: Double,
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
    val direction: String, // lent | borrowed
    val counterpartyName: String,
    val principalAmount: Double,
    val totalOutstanding: Double,
    val status: String,
    val expectedRepaymentDate: String,
)
