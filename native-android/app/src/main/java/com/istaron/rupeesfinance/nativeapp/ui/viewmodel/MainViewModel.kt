package com.istaron.rupeesfinance.nativeapp.ui.viewmodel

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.data.model.CaptchaChallenge
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.data.model.UserProfile
import com.istaron.rupeesfinance.nativeapp.data.remote.FinanceApiClient
import com.istaron.rupeesfinance.nativeapp.data.repository.FinanceRepository
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.format.DateTimeFormatter

data class MainUiState(
    val checkingSession: Boolean = true,
    val user: UserProfile? = null,
    val captcha: CaptchaChallenge = CaptchaChallenge(enabled = true),
    val authLoading: Boolean = false,
    val authError: String? = null,
    val dashboardLoading: Boolean = false,
    val stats: DashboardStats = DashboardStats(),
    val transactions: List<TransactionItem> = emptyList(),
    val budgets: List<BudgetItem> = emptyList(),
    val goals: List<SavingsGoalItem> = emptyList(),
    val ious: List<IouItem> = emptyList(),
    val message: String? = null,
)

class MainViewModel(app: Application) : AndroidViewModel(app) {
    private val repo = FinanceRepository(FinanceApiClient(app))

    private val _ui = MutableStateFlow(MainUiState())
    val ui: StateFlow<MainUiState> = _ui.asStateFlow()

    init {
        bootstrap()
    }

    fun bootstrap() {
        viewModelScope.launch {
            _ui.update { it.copy(checkingSession = true, authError = null) }
            val session = repo.checkSession().getOrNull()
            if (session != null) {
                _ui.update { it.copy(checkingSession = false, user = session) }
                refreshDashboard()
            } else {
                _ui.update { it.copy(checkingSession = false, user = null) }
                refreshCaptcha()
            }
        }
    }

    fun refreshCaptcha() {
        viewModelScope.launch {
            repo.fetchCaptcha().onSuccess { ch ->
                _ui.update { it.copy(captcha = ch) }
            }
        }
    }

    fun login(identifier: String, password: String, captchaAnswer: String) {
        if (identifier.isBlank() || password.isBlank()) {
            _ui.update { it.copy(authError = "Email/username and password are required.") }
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(authLoading = true, authError = null) }
            val res = repo.login(
                identifier = identifier,
                password = password,
                captchaToken = _ui.value.captcha.captchaToken,
                captchaAnswer = captchaAnswer,
            )
            res.onSuccess { user ->
                _ui.update { it.copy(authLoading = false, user = user, authError = null) }
                refreshDashboard()
            }.onFailure { err ->
                _ui.update { it.copy(authLoading = false, authError = err.message ?: "Sign in failed") }
                refreshCaptcha()
            }
        }
    }

    fun register(username: String, email: String, password: String, captchaAnswer: String) {
        if (username.isBlank() || email.isBlank() || password.isBlank()) {
            _ui.update { it.copy(authError = "Username, email, and password are required.") }
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(authLoading = true, authError = null) }
            val res = repo.register(
                username = username,
                email = email,
                password = password,
                captchaToken = _ui.value.captcha.captchaToken,
                captchaAnswer = captchaAnswer,
            )
            res.onSuccess { user ->
                _ui.update { it.copy(authLoading = false, user = user, authError = null) }
                refreshDashboard()
            }.onFailure { err ->
                _ui.update { it.copy(authLoading = false, authError = err.message ?: "Registration failed") }
                refreshCaptcha()
            }
        }
    }

    fun logout() {
        viewModelScope.launch {
            repo.logout()
            _ui.update {
                MainUiState(
                    checkingSession = false,
                    user = null,
                )
            }
            refreshCaptcha()
        }
    }

    fun refreshDashboard() {
        viewModelScope.launch {
            _ui.update { it.copy(dashboardLoading = true) }
            val month = LocalDate.now().format(DateTimeFormatter.ofPattern("yyyy-MM"))
            val statsD = async { repo.fetchStats() }
            val txsD = async { repo.fetchTransactions(100) }
            val budgetsD = async { repo.fetchBudgets(month) }
            val goalsD = async { repo.fetchSavingsGoals() }
            val iousD = async { repo.fetchIous() }

            _ui.update { state ->
                state.copy(
                    dashboardLoading = false,
                    stats = statsD.await().getOrDefault(state.stats),
                    transactions = txsD.await().getOrDefault(state.transactions),
                    budgets = budgetsD.await().getOrDefault(state.budgets),
                    goals = goalsD.await().getOrDefault(state.goals),
                    ious = iousD.await().getOrDefault(state.ious),
                )
            }
        }
    }

    fun addTransaction(type: String, amountText: String, category: String, date: String, description: String) {
        val amount = amountText.toDoubleOrNull()
        if (amount == null || amount <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid amount greater than 0.") }
            return
        }
        val cleanDate = date.trim().ifBlank { LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE) }
        viewModelScope.launch {
            repo.addTransaction(type, amount, category, cleanDate, description)
                .onSuccess {
                    _ui.update { it.copy(message = "Transaction saved.") }
                    refreshDashboard()
                }
                .onFailure { err ->
                    _ui.update { it.copy(message = err.message ?: "Could not save transaction.") }
                }
        }
    }

    fun deleteTransaction(id: Int) {
        viewModelScope.launch {
            repo.deleteTransaction(id)
                .onSuccess {
                    _ui.update { it.copy(message = "Transaction deleted.") }
                    refreshDashboard()
                }
                .onFailure { err ->
                    _ui.update { it.copy(message = err.message ?: "Could not delete transaction.") }
                }
        }
    }

    fun createGoal(name: String, targetText: String, targetDate: String) {
        val target = targetText.toDoubleOrNull()
        if (name.isBlank() || target == null || target <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid goal name and target amount.") }
            return
        }
        viewModelScope.launch {
            repo.createSavingsGoal(name, target, targetDate.ifBlank { null })
                .onSuccess {
                    _ui.update { it.copy(message = "Savings goal created.") }
                    refreshDashboard()
                }
                .onFailure { err ->
                    _ui.update { it.copy(message = err.message ?: "Could not create goal.") }
                }
        }
    }

    fun contributeGoal(goalUid: String, amountText: String) {
        val amount = amountText.toDoubleOrNull()
        if (amount == null || amount <= 0.0) {
            _ui.update { it.copy(message = "Enter a valid contribution amount.") }
            return
        }
        viewModelScope.launch {
            repo.contributeToGoal(goalUid, amount)
                .onSuccess {
                    _ui.update { it.copy(message = "Contribution added to goal.") }
                    refreshDashboard()
                }
                .onFailure { err ->
                    _ui.update { it.copy(message = err.message ?: "Could not contribute.") }
                }
        }
    }

    fun clearMessage() {
        _ui.update { it.copy(message = null) }
    }
}
