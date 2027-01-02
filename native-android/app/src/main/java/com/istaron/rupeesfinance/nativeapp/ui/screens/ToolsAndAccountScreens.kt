package com.istaron.rupeesfinance.nativeapp.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Logout
import androidx.compose.material.icons.filled.AccountBalanceWallet
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Autorenew
import androidx.compose.material.icons.filled.Calculate
import androidx.compose.material.icons.filled.CurrencyExchange
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.Handshake
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Subscriptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.istaron.rupeesfinance.nativeapp.data.model.AiPlanItem
import com.istaron.rupeesfinance.nativeapp.data.model.InvoiceItem
import com.istaron.rupeesfinance.nativeapp.data.model.LoanEmiResult
import com.istaron.rupeesfinance.nativeapp.data.model.PlanCardItem
import com.istaron.rupeesfinance.nativeapp.data.model.RecurringRuleItem
import com.istaron.rupeesfinance.nativeapp.data.model.ReportsSummaryData
import com.istaron.rupeesfinance.nativeapp.data.model.SessionDevice
import com.istaron.rupeesfinance.nativeapp.data.model.UserProfile
import com.istaron.rupeesfinance.nativeapp.ui.theme.BorderSubtle
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandNavy
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandTint
import com.istaron.rupeesfinance.nativeapp.ui.theme.ExpenseRed
import com.istaron.rupeesfinance.nativeapp.ui.theme.IncomeGreen
import com.istaron.rupeesfinance.nativeapp.ui.theme.SurfaceWhite
import com.istaron.rupeesfinance.nativeapp.ui.theme.TextSecondary

enum class SubPage(val title: String) {
    AI_PLANNER("AI Budget Planner"),
    AUTOMATION("Automation & Recurring"),
    SAVINGS_GOALS("Savings Goals"),
    IOU_LEDGER("Lending & IOU Ledger"),
    REPORTS("Reports & GST"),
    CALCULATORS("Loan EMI Calculator"),
    CURRENCY("Currency Converter"),
    SUBSCRIPTION("Subscription & Promo Codes"),
    SETTINGS("Settings & Sessions"),
}

private data class HubItem(val page: SubPage, val label: String, val icon: ImageVector, val isPaid: Boolean = false)

@Composable
fun MoreHubScreen(
    planId: String,
    onOpenPage: (SubPage) -> Unit,
    onLogout: () -> Unit,
) {
    val itemsList = remember {
        listOf(
            HubItem(SubPage.AI_PLANNER, "AI Planner", Icons.Default.AutoAwesome, isPaid = true),
            HubItem(SubPage.AUTOMATION, "Automation", Icons.Default.Autorenew, isPaid = true),
            HubItem(SubPage.SAVINGS_GOALS, "Savings Goals", Icons.Default.AccountBalanceWallet),
            HubItem(SubPage.IOU_LEDGER, "Lending & IOU", Icons.Default.Handshake),
            HubItem(SubPage.REPORTS, "Reports", Icons.Default.Description),
            HubItem(SubPage.CALCULATORS, "Calculators", Icons.Default.Calculate),
            HubItem(SubPage.CURRENCY, "Currency", Icons.Default.CurrencyExchange),
            HubItem(SubPage.SUBSCRIPTION, "Subscription", Icons.Default.Subscriptions),
            HubItem(SubPage.SETTINGS, "Settings", Icons.Default.Settings),
        )
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Text("All Tools & Features", style = MaterialTheme.typography.titleMedium)
        }
        items(itemsList.chunked(2)) { pair ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                pair.forEach { item ->
                    val goldBg = if (item.isPaid) Color(0xFFFFFBF0) else SurfaceWhite
                    val goldBorder = if (item.isPaid) Color(0xFFEDD69D) else BorderSubtle
                    val locked = item.isPaid && planId == "free"
                    Card(
                        modifier = Modifier.weight(1f).clickable { onOpenPage(item.page) },
                        shape = RoundedCornerShape(12.dp),
                        colors = CardDefaults.cardColors(containerColor = goldBg),
                        border = BorderStroke(1.dp, goldBorder),
                    ) {
                        Row(
                            Modifier.padding(14.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Icon(item.icon, contentDescription = null, tint = BrandNavy)
                            Text(item.label, modifier = Modifier.weight(1f), fontWeight = FontWeight.Medium)
                            if (locked) Icon(Icons.Default.Lock, contentDescription = "Paid plan", tint = TextSecondary)
                        }
                    }
                }
                if (pair.size == 1) Spacer(Modifier.weight(1f))
            }
        }
        item {
            Spacer(Modifier.height(6.dp))
            OutlinedButton(onClick = onLogout, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(10.dp)) {
                Icon(Icons.AutoMirrored.Filled.Logout, contentDescription = null, modifier = Modifier.padding(end = 6.dp))
                Text("Sign Out")
            }
        }
    }
}

@Composable
fun AiPlannerScreen(
    plans: List<AiPlanItem>,
    loading: Boolean,
    avgIncome: Double,
    avgExpense: Double,
    onGenerate: (String, String, String, String, String) -> Unit,
    onApplyPlan: (String) -> Unit,
) {
    var income by remember { mutableStateOf(if (avgIncome > 0) avgIncome.toInt().toString() else "50000") }
    var fixed by remember { mutableStateOf("15000") }
    var variable by remember { mutableStateOf(if (avgExpense > 0) avgExpense.toInt().toString() else "10000") }
    var targetPct by remember { mutableStateOf("20") }
    var goal by remember { mutableStateOf("Emergency fund") }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Generate AI Monthly Budget", fontWeight = FontWeight.SemiBold)
                    OutlinedTextField(value = income, onValueChange = { income = it }, label = { Text("Monthly Income (₹)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.fillMaxWidth())
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(value = fixed, onValueChange = { fixed = it }, label = { Text("Fixed (₹)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.weight(1f))
                        OutlinedTextField(value = variable, onValueChange = { variable = it }, label = { Text("Variable (₹)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.weight(1f))
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(value = targetPct, onValueChange = { targetPct = it }, label = { Text("Savings %") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f))
                        OutlinedTextField(value = goal, onValueChange = { goal = it }, label = { Text("Goal") }, modifier = Modifier.weight(2f))
                    }
                    Button(onClick = { onGenerate(income, fixed, variable, targetPct, goal) }, enabled = !loading, modifier = Modifier.fillMaxWidth()) {
                        Text(if (loading) "Generating..." else "Generate AI Budget")
                    }
                }
            }
        }
        item { Text("Saved AI Plans (${plans.size})", style = MaterialTheme.typography.titleMedium) }
        if (plans.isEmpty()) {
            item { EmptyCard("No AI budget plans saved yet (Pro/Premium feature).") }
        } else {
            items(plans, key = { it.planUid }) { p ->
                Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("${p.monthYear} · Income ${formatInr(p.monthlyIncome)}", fontWeight = FontWeight.SemiBold)
                        Text(p.summary, style = MaterialTheme.typography.bodyMedium, color = TextSecondary)
                        OutlinedButton(onClick = { onApplyPlan(p.planUid) }, modifier = Modifier.align(Alignment.End)) { Text("Apply to Month") }
                    }
                }
            }
        }
    }
}

@Composable
fun AutomationScreen(
    rules: List<RecurringRuleItem>,
    onCreateRule: (type: String, amount: String, category: String, description: String, frequency: String) -> Unit,
    onToggleRule: (String) -> Unit,
    onDeleteRule: (String) -> Unit,
) {
    var showAdd by remember { mutableStateOf(false) }
    var rType by remember { mutableStateOf("expense") }
    var rAmt by remember { mutableStateOf("") }
    var rCat by remember { mutableStateOf("Rent/EMI") }
    var rDesc by remember { mutableStateOf("") }
    var rFreq by remember { mutableStateOf("monthly") }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text("Recurring Schedules (${rules.size})", style = MaterialTheme.typography.titleMedium)
                Button(onClick = { showAdd = true }, shape = RoundedCornerShape(8.dp)) { Text("+ Add Schedule") }
            }
        }
        if (rules.isEmpty()) {
            item { EmptyCard("No recurring schedules yet. Add Salary, Rent, or SIPs to auto-log on schedule.") }
        } else {
            items(rules, key = { it.ruleUid }) { r ->
                Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("${r.description.ifBlank { r.category }} (${r.frequency})", fontWeight = FontWeight.SemiBold)
                            Text(formatInr(r.amount), fontWeight = FontWeight.Bold, color = if (r.type == "income") IncomeGreen else ExpenseRed)
                        }
                        Text("${r.category} · Next: ${r.nextRunDate} · ${if (r.isActive) "Active" else "Paused"}", style = MaterialTheme.typography.labelMedium)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                            OutlinedButton(onClick = { onToggleRule(r.ruleUid) }) { Text(if (r.isActive) "Pause" else "Resume") }
                            TextButton(onClick = { onDeleteRule(r.ruleUid) }) { Text("Delete", color = ExpenseRed) }
                        }
                    }
                }
            }
        }
    }

    if (showAdd) {
        AlertDialog(
            onDismissRequest = { showAdd = false },
            title = { Text("New Recurring Rule") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = rType == "expense", onClick = { rType = "expense"; rCat = "Rent/EMI" }, label = { Text("Expense") })
                        FilterChip(selected = rType == "income", onClick = { rType = "income"; rCat = "Salary" }, label = { Text("Income") })
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = rFreq == "monthly", onClick = { rFreq = "monthly" }, label = { Text("Monthly") })
                        FilterChip(selected = rFreq == "weekly", onClick = { rFreq = "weekly" }, label = { Text("Weekly") })
                    }
                    OutlinedTextField(value = rAmt, onValueChange = { rAmt = it }, label = { Text("Amount (₹)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), singleLine = true)
                    OutlinedTextField(value = rCat, onValueChange = { rCat = it }, label = { Text("Category") }, singleLine = true)
                    OutlinedTextField(value = rDesc, onValueChange = { rDesc = it }, label = { Text("Description") }, singleLine = true)
                }
            },
            confirmButton = {
                Button(onClick = {
                    onCreateRule(rType, rAmt, rCat, rDesc, rFreq)
                    rAmt = ""; rDesc = ""; showAdd = false
                }) { Text("Save") }
            },
            dismissButton = { TextButton(onClick = { showAdd = false }) { Text("Cancel") } },
        )
    }
}

@Composable
fun ReportsScreen(reports: ReportsSummaryData, onSelectFy: (String) -> Unit) {
    val fys = remember(reports.availableFys) { listOf("all") + reports.availableFys }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                fys.forEach { fy ->
                    FilterChip(
                        selected = reports.selectedFy == fy,
                        onClick = { onSelectFy(fy) },
                        label = { Text(if (fy == "all") "All Time" else "FY $fy") },
                    )
                }
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Income", formatInr(reports.income), IncomeGreen, Modifier.weight(1f))
                KpiCard("Expenses", formatInr(reports.expense), ExpenseRed, Modifier.weight(1f))
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Net Cash Flow", formatInr(reports.savings), BrandNavy, Modifier.weight(1f))
                KpiCard("Total GST", formatInr(reports.gstPaid), BrandPrimary, Modifier.weight(1f))
            }
        }
        item { Text("GST Breakdown by Category", style = MaterialTheme.typography.titleMedium) }
        if (reports.gstBreakdown.isEmpty()) {
            item { EmptyCard("No GST-bearing expenses in this period.") }
        } else {
            items(reports.gstBreakdown) { (cat, amt) ->
                Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                    Row(Modifier.fillMaxWidth().padding(14.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(cat, fontWeight = FontWeight.Medium)
                        Text(formatInr(amt), fontWeight = FontWeight.Bold, color = BrandNavy)
                    }
                }
            }
        }
    }
}

@Composable
fun CalculatorsScreen(emiResult: LoanEmiResult?, onCalculate: (String, String, String) -> Unit) {
    var principal by remember { mutableStateOf("1000000") }
    var rate by remember { mutableStateOf("8.5") }
    var years by remember { mutableStateOf("10") }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Indian Loan EMI & Tax Benefit", fontWeight = FontWeight.SemiBold)
                    OutlinedTextField(value = principal, onValueChange = { principal = it }, label = { Text("Loan Principal (₹)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.fillMaxWidth())
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(value = rate, onValueChange = { rate = it }, label = { Text("Interest (% p.a.)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.weight(1f))
                        OutlinedTextField(value = years, onValueChange = { years = it }, label = { Text("Tenure (Years)") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f))
                    }
                    Button(onClick = { onCalculate(principal, rate, years) }, modifier = Modifier.fillMaxWidth()) { Text("Calculate EMI") }
                }
            }
        }
        if (emiResult != null) {
            item {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    KpiCard("Monthly EMI", formatInr(emiResult.emi), BrandNavy, Modifier.weight(1f))
                    KpiCard("Total Interest", formatInr(emiResult.totalInterest), ExpenseRed, Modifier.weight(1f))
                }
            }
            item {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    KpiCard("Sec 24(b) Tax", formatInr(emiResult.sec24Benefit), IncomeGreen, Modifier.weight(1f))
                    KpiCard("Sec 80C Tax", formatInr(emiResult.sec80cBenefit), IncomeGreen, Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
fun CurrencyScreen(resultText: String?, onConvert: (String, String, String) -> Unit) {
    var amount by remember { mutableStateOf("100") }
    var fromCur by remember { mutableStateOf("USD") }
    var toCur by remember { mutableStateOf("INR") }
    val currencies = listOf("USD", "INR", "AED", "GBP", "EUR", "SGD")

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Live Currency Converter", fontWeight = FontWeight.SemiBold)
                    OutlinedTextField(value = amount, onValueChange = { amount = it }, label = { Text("Amount") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.fillMaxWidth())
                    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        currencies.forEach { c ->
                            FilterChip(selected = fromCur == c, onClick = { fromCur = c }, label = { Text(c) })
                        }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("$fromCur  →  $toCur", fontWeight = FontWeight.Bold, color = BrandNavy)
                        OutlinedButton(onClick = { val tmp = fromCur; fromCur = toCur; toCur = tmp }) { Text("⇄ Swap") }
                    }
                    Button(onClick = { onConvert(amount, fromCur, toCur) }, modifier = Modifier.fillMaxWidth()) { Text("Convert") }
                    if (!resultText.isNullOrBlank()) {
                        Surface(color = BrandTint, shape = RoundedCornerShape(10.dp), modifier = Modifier.fillMaxWidth()) {
                            Text(resultText, color = BrandNavy, fontWeight = FontWeight.Bold, modifier = Modifier.padding(12.dp))
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun SubscriptionScreen(
    currentPlanId: String,
    plans: List<PlanCardItem>,
    invoices: List<InvoiceItem>,
    promoMessage: String?,
    onValidatePromo: (code: String, provider: String) -> Unit,
    onActivateFree: () -> Unit,
    onCheckout: (planId: String, provider: String, promoCode: String) -> Unit,
) {
    var provider by remember { mutableStateOf("razorpay") }
    var promoCode by remember { mutableStateOf("") }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = BrandTint), modifier = Modifier.fillMaxWidth()) {
                Text("Active Plan: ${currentPlanId.uppercase()}", fontWeight = FontWeight.Bold, color = BrandNavy, modifier = Modifier.padding(14.dp))
            }
        }
        items(plans, key = { it.id }) { p ->
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, if (p.id == "pro") BrandPrimary else BorderSubtle)) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(p.name.uppercase(), fontWeight = FontWeight.Bold, color = BrandNavy)
                        Text("$${p.priceUsd}/mo", fontWeight = FontWeight.Bold)
                    }
                    Text(p.description, style = MaterialTheme.typography.bodyMedium, color = TextSecondary)
                    if (p.id == "free") {
                        OutlinedButton(onClick = onActivateFree, modifier = Modifier.fillMaxWidth()) { Text("Activate Free") }
                    } else {
                        Button(onClick = { onCheckout(p.id, provider, promoCode) }, modifier = Modifier.fillMaxWidth()) { Text("Upgrade to ${p.name}") }
                    }
                }
            }
        }
        item {
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Payment Gateway & Promo Code", fontWeight = FontWeight.SemiBold)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(selected = provider == "razorpay", onClick = { provider = "razorpay" })
                        Text("Razorpay (INR)")
                        Spacer(Modifier.weight(1f))
                        RadioButton(selected = provider == "stripe", onClick = { provider = "stripe" })
                        Text("Stripe (USD)")
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(
                            value = promoCode,
                            onValueChange = { promoCode = it.uppercase() },
                            label = { Text("Promo code") },
                            singleLine = true,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.weight(1f),
                        )
                        Button(onClick = { onValidatePromo(promoCode, provider) }, shape = RoundedCornerShape(10.dp)) { Text("Apply") }
                    }
                    if (!promoMessage.isNullOrBlank()) {
                        Surface(color = BrandTint, shape = RoundedCornerShape(8.dp), modifier = Modifier.fillMaxWidth()) {
                            Text(promoMessage, color = BrandNavy, modifier = Modifier.padding(10.dp))
                        }
                    }
                }
            }
        }
        if (invoices.isNotEmpty()) {
            item { Text("Billing Invoices", style = MaterialTheme.typography.titleMedium) }
            items(invoices) { inv ->
                Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                    Row(Modifier.fillMaxWidth().padding(12.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("${inv.invoiceNumber} (${inv.planId})", fontWeight = FontWeight.Medium)
                        Text("${inv.currency} ${"%.2f".format(inv.amount)} · ${inv.status}", style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        }
    }
}

@Composable
fun SettingsScreen(
    user: UserProfile?,
    sessions: List<SessionDevice>,
    onRevokeSession: (String) -> Unit,
    onLogout: () -> Unit,
) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(user?.username ?: "User", fontWeight = FontWeight.Bold)
                    Text(user?.email ?: "", style = MaterialTheme.typography.labelMedium)
                    Text("Plan: ${(user?.planId ?: "free").uppercase()}", color = BrandPrimary, fontWeight = FontWeight.SemiBold)
                }
            }
        }
        item { Text("Active Devices & Sessions (${sessions.size})", style = MaterialTheme.typography.titleMedium) }
        items(sessions, key = { it.sessionUid }) { s ->
            Card(shape = RoundedCornerShape(12.dp), colors = CardDefaults.cardColors(containerColor = SurfaceWhite), border = BorderStroke(1.dp, BorderSubtle)) {
                Row(Modifier.fillMaxWidth().padding(12.dp), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(s.deviceInfo + if (s.isCurrent) " (Current)" else "", fontWeight = FontWeight.Medium)
                        Text("${s.ipAddress} · ${s.lastSeenAt.take(10)}", style = MaterialTheme.typography.labelMedium)
                    }
                    if (!s.isCurrent) {
                        TextButton(onClick = { onRevokeSession(s.sessionUid) }) { Text("Sign Out", color = ExpenseRed) }
                    }
                }
            }
        }
        item {
            Button(onClick = onLogout, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(10.dp)) { Text("Sign Out of This Device") }
        }
    }
}
