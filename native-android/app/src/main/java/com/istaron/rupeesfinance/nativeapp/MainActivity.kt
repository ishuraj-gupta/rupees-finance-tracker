package com.istaron.rupeesfinance.nativeapp

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.material3.TextButton
import androidx.compose.ui.unit.dp
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Logout
import androidx.compose.material.icons.automirrored.filled.ReceiptLong
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Analytics
import androidx.compose.material.icons.filled.Apps
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Tune
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.ui.screens.AddOrEditTransactionDialog
import com.istaron.rupeesfinance.nativeapp.ui.screens.AiPlannerScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.AnalyticsTab
import com.istaron.rupeesfinance.nativeapp.ui.screens.AutomationScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.BudgetsTab
import com.istaron.rupeesfinance.nativeapp.ui.screens.CalculatorsScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.CurrencyScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.IouLedgerScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.LoginScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.MoreHubScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.OverviewTab
import com.istaron.rupeesfinance.nativeapp.ui.screens.ReportsScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.SavingsGoalsScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.SettingsScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.StatementImportDialog
import com.istaron.rupeesfinance.nativeapp.ui.screens.SubPage
import com.istaron.rupeesfinance.nativeapp.ui.screens.SubscriptionScreen
import com.istaron.rupeesfinance.nativeapp.ui.screens.TransactionsTab
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.RupeesFinanceTheme
import com.istaron.rupeesfinance.nativeapp.ui.theme.SlateBg
import com.istaron.rupeesfinance.nativeapp.ui.theme.SurfaceWhite
import com.istaron.rupeesfinance.nativeapp.ui.viewmodel.MainViewModel

class MainActivity : ComponentActivity() {
    private val viewModel: MainViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleIncomingIntent(intent)
        setContent {
            RupeesFinanceTheme {
                RupeesNativeApp(viewModel)
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun handleIncomingIntent(intent: Intent?) {
        val data = intent?.data ?: return
        if (data.scheme == "rupeesfinance" && data.host == "auth") {
            viewModel.handleGoogleAuthCallback(data)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RupeesNativeApp(vm: MainViewModel) {
    val state by vm.ui.collectAsState()
    val context = LocalContext.current
    val snackbarHostState = remember { SnackbarHostState() }

    var selectedTab by remember { mutableIntStateOf(0) }
    var activeSubPage by remember { mutableStateOf<SubPage?>(null) }
    var showAddDialog by remember { mutableStateOf(false) }
    var editingTx by remember { mutableStateOf<TransactionItem?>(null) }
    var repeatingTx by remember { mutableStateOf<TransactionItem?>(null) }

    val openCustomTab: (String) -> Unit = { url ->
        runCatching {
            CustomTabsIntent.Builder().build().launchUrl(context, Uri.parse(url))
        }.onFailure {
            runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
        }
    }

    val statementPicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri != null) {
            var name = "statement.csv"
            context.contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0 && cursor.moveToFirst()) {
                    name = cursor.getString(idx) ?: name
                }
            }
            vm.previewImportUri(uri, name)
        }
    }

    LaunchedEffect(state.message) {
        val msg = state.message ?: return@LaunchedEffect
        snackbarHostState.showSnackbar(msg)
        vm.clearMessage()
    }

    if (state.checkingSession) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = BrandPrimary)
        }
        return
    }

    if (state.user == null) {
        LoginScreen(
            googleConfigured = state.googleConfigured,
            captcha = state.captcha,
            pendingOtp = state.pendingOtp,
            loading = state.authLoading,
            error = state.authError,
            onGoogleAuthClick = { intentMode -> openCustomTab(vm.googleLoginUrl(intentMode)) },
            onRefreshCaptcha = vm::refreshCaptcha,
            onLogin = vm::login,
            onRegister = vm::register,
            onVerifyOtp = vm::verifyRegisterOtp,
            onResendOtp = vm::resendRegisterOtp,
            onCancelOtp = vm::cancelOtpFlow,
        )
        return
    }

    if (activeSubPage != null) {
        BackHandler { activeSubPage = null }
    }

    Scaffold(
        containerColor = SlateBg,
        snackbarHost = { SnackbarHost(snackbarHostState) },
        topBar = {
            TopAppBar(
                navigationIcon = {
                    if (activeSubPage != null) {
                        IconButton(onClick = { activeSubPage = null }) {
                            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                        }
                    }
                },
                title = { Text(activeSubPage?.title ?: "Rupees Finance", fontWeight = FontWeight.Bold) },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = SurfaceWhite),
                actions = {
                    IconButton(onClick = vm::refreshAll) {
                        Icon(Icons.Default.Refresh, contentDescription = "Refresh")
                    }
                    IconButton(onClick = vm::logout) {
                        Icon(Icons.AutoMirrored.Filled.Logout, contentDescription = "Sign Out")
                    }
                },
            )
        },
        floatingActionButton = {
            if (activeSubPage == null && (selectedTab == 0 || selectedTab == 1)) {
                FloatingActionButton(
                    onClick = { showAddDialog = true },
                    containerColor = BrandPrimary,
                    contentColor = Color.White,
                ) {
                    Icon(Icons.Default.Add, contentDescription = "Add Transaction")
                }
            }
        },
        bottomBar = {
            NavigationBar(containerColor = SurfaceWhite) {
                NavigationBarItem(
                    selected = activeSubPage == null && selectedTab == 0,
                    onClick = { activeSubPage = null; selectedTab = 0 },
                    icon = { Icon(Icons.Default.Dashboard, contentDescription = "Overview") },
                    label = { Text("Overview") },
                )
                NavigationBarItem(
                    selected = activeSubPage == null && selectedTab == 1,
                    onClick = { activeSubPage = null; selectedTab = 1 },
                    icon = { Icon(Icons.AutoMirrored.Filled.ReceiptLong, contentDescription = "Ledger") },
                    label = { Text("Ledger") },
                )
                NavigationBarItem(
                    selected = activeSubPage == null && selectedTab == 2,
                    onClick = { activeSubPage = null; selectedTab = 2 },
                    icon = { Icon(Icons.Default.Analytics, contentDescription = "Analytics") },
                    label = { Text("Analytics") },
                )
                NavigationBarItem(
                    selected = activeSubPage == null && selectedTab == 3,
                    onClick = { activeSubPage = null; selectedTab = 3 },
                    icon = { Icon(Icons.Default.Tune, contentDescription = "Budgets") },
                    label = { Text("Budgets") },
                )
                NavigationBarItem(
                    selected = activeSubPage != null || selectedTab == 4,
                    onClick = { activeSubPage = null; selectedTab = 4 },
                    icon = { Icon(Icons.Default.Apps, contentDescription = "More") },
                    label = { Text("More") },
                )
            }
        },
    ) { innerPadding ->
        Column(Modifier.padding(innerPadding).fillMaxSize()) {
            if (state.isOffline || state.pendingSyncCount > 0) {
                Surface(
                    color = Color(0xFFFFFBEB),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 6.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = buildString {
                                append(if (state.isOffline) "Offline — using local phone cache" else "Online")
                                if (state.pendingSyncCount > 0) append(" · ${state.pendingSyncCount} pending sync")
                            },
                            color = Color(0xFF92400E),
                        )
                        TextButton(onClick = vm::refreshAll) {
                            Text("Sync")
                        }
                    }
                }
            }
            Box(Modifier.weight(1f).fillMaxSize()) {
            val sub = activeSubPage
            if (sub != null) {
                when (sub) {
                    SubPage.AI_PLANNER -> AiPlannerScreen(
                        plans = state.aiPlans,
                        loading = state.aiLoading,
                        avgIncome = state.stats.income,
                        avgExpense = state.stats.expense,
                        onGenerate = vm::generateAiBudget,
                        onApplyPlan = vm::applyAiPlan,
                    )
                    SubPage.AUTOMATION -> AutomationScreen(
                        rules = state.recurringRules,
                        onCreateRule = vm::createRecurringRule,
                        onToggleRule = vm::toggleRecurringRule,
                        onDeleteRule = vm::deleteRecurringRule,
                    )
                    SubPage.SAVINGS_GOALS -> SavingsGoalsScreen(
                        goals = state.goals,
                        onCreateGoal = vm::createGoal,
                        onAddEntry = vm::addGoalEntry,
                    )
                    SubPage.IOU_LEDGER -> IouLedgerScreen(
                        ious = state.ious,
                        onCreateIou = vm::createIou,
                        onAddRepayment = vm::addIouRepayment,
                        onResendVerification = vm::resendIouVerification,
                    )
                    SubPage.REPORTS -> ReportsScreen(reports = state.reports, onSelectFy = vm::loadReportsFy)
                    SubPage.CALCULATORS -> CalculatorsScreen(emiResult = state.emiResult, onCalculate = vm::calculateLoanEmi)
                    SubPage.CURRENCY -> CurrencyScreen(resultText = state.currencyResult, onConvert = vm::convertCurrency)
                    SubPage.SUBSCRIPTION -> SubscriptionScreen(
                        currentPlanId = state.user?.planId ?: "free",
                        plans = state.plans,
                        invoices = state.invoices,
                        promoMessage = state.promoMessage,
                        onValidatePromo = vm::validatePromoCode,
                        onActivateFree = vm::activateFreePlan,
                        onCheckout = { pid, prov, promo -> vm.checkoutPlan(pid, prov, promo, openCustomTab) },
                    )
                    SubPage.SETTINGS -> SettingsScreen(
                        user = state.user,
                        sessions = state.sessions,
                        onRevokeSession = vm::revokeSession,
                        onLogout = vm::logout,
                    )
                }
            } else {
                when (selectedTab) {
                    0 -> OverviewTab(
                        stats = state.stats,
                        recent = state.transactions,
                        goals = state.goals,
                        ious = state.ious,
                        onEditTx = { editingTx = it },
                        onRepeatTx = { repeatingTx = it },
                        onDeleteTx = vm::deleteTransaction,
                    )
                    1 -> TransactionsTab(
                        transactions = state.transactions,
                        onPickStatementFile = {
                            statementPicker.launch(
                                arrayOf(
                                    "text/csv",
                                    "text/comma-separated-values",
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                    "application/octet-stream",
                                ),
                            )
                        },
                        onEditTx = { editingTx = it },
                        onRepeatTx = { repeatingTx = it },
                        onDeleteTx = vm::deleteTransaction,
                    )
                    2 -> AnalyticsTab(
                        data = state.analytics,
                        selectedPeriod = state.analyticsPeriod,
                        includeFuture = state.analyticsFuture,
                        onChangeOptions = vm::setAnalyticsOptions,
                    )
                    3 -> BudgetsTab(
                        budgets = state.budgets,
                        onSetupBudget = vm::setupQuickBudget,
                        onEditCategory = vm::updateBudgetCategory,
                    )
                    else -> MoreHubScreen(
                        planId = state.user?.planId ?: "free",
                        onOpenPage = { activeSubPage = it },
                        onLogout = vm::logout,
                    )
                }
            }
        }
        }
    }

    if (showAddDialog) {
        AddOrEditTransactionDialog(
            onDismiss = { showAddDialog = false },
            onSave = { _, type, amount, cat, date, desc ->
                vm.addTransaction(type, amount, cat, date, desc)
                showAddDialog = false
            },
        )
    }

    if (editingTx != null) {
        AddOrEditTransactionDialog(
            initial = editingTx,
            isRepeat = false,
            onDismiss = { editingTx = null },
            onSave = { id, type, amount, cat, date, desc ->
                if (id != null) vm.updateTransaction(id, type, amount, cat, date, desc)
                editingTx = null
            },
        )
    }

    if (repeatingTx != null) {
        AddOrEditTransactionDialog(
            initial = repeatingTx,
            isRepeat = true,
            onDismiss = { repeatingTx = null },
            onSave = { _, type, amount, cat, date, desc ->
                vm.addTransaction(type, amount, cat, date, desc)
                repeatingTx = null
            },
        )
    }

    if (state.importPreviewRows.isNotEmpty()) {
        StatementImportDialog(
            rows = state.importPreviewRows,
            onToggleRow = vm::toggleImportRow,
            onCommit = vm::commitImport,
            onDismiss = vm::clearImportPreview,
        )
    }
}
