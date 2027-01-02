package com.istaron.rupeesfinance.nativeapp.ui.screens

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.data.model.TransactionItem
import com.istaron.rupeesfinance.nativeapp.ui.theme.BorderSubtle
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandNavy
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandTint
import com.istaron.rupeesfinance.nativeapp.ui.theme.ExpenseRed
import com.istaron.rupeesfinance.nativeapp.ui.theme.IncomeGreen
import com.istaron.rupeesfinance.nativeapp.ui.theme.SurfaceWhite
import com.istaron.rupeesfinance.nativeapp.ui.theme.TextSecondary
import java.text.NumberFormat
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

private val inrFormat: NumberFormat = NumberFormat.getCurrencyInstance(Locale("en", "IN"))

fun formatInr(amount: Double): String = inrFormat.format(amount)

@Composable
fun OverviewTab(
    stats: DashboardStats,
    recent: List<TransactionItem>,
    onDeleteTx: (Int) -> Unit,
) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Total Income", formatInr(stats.income), IncomeGreen, Modifier.weight(1f))
                KpiCard("Total Expenses", formatInr(stats.expense), ExpenseRed, Modifier.weight(1f))
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Net Savings", formatInr(stats.savings), BrandNavy, Modifier.weight(1f))
                KpiCard("Entries Logged", "${stats.transactionCount}", BrandPrimary, Modifier.weight(1f))
            }
        }
        item {
            Text(
                "Recent Transactions",
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.padding(top = 6.dp),
            )
        }
        if (recent.isEmpty()) {
            item {
                EmptyCard("No transactions yet. Tap + to add your first income or expense.")
            }
        } else {
            items(recent.take(6), key = { it.id }) { tx ->
                TransactionCard(tx = tx, onDelete = { onDeleteTx(tx.id) })
            }
        }
    }
}

@Composable
fun TransactionsTab(
    transactions: List<TransactionItem>,
    onDeleteTx: (Int) -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var filter by remember { mutableStateOf("all") }

    val filtered = remember(transactions, query, filter) {
        transactions.filter { tx ->
            val matchType = filter == "all" || tx.type == filter
            val q = query.trim().lowercase()
            val matchQuery = q.isEmpty() ||
                tx.description.lowercase().contains(q) ||
                tx.category.lowercase().contains(q)
            matchType && matchQuery
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                label = { Text("Search description or category") },
                singleLine = true,
                shape = RoundedCornerShape(10.dp),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("all" to "All", "income" to "Income", "expense" to "Expense").forEach { (key, label) ->
                    FilterChip(
                        selected = filter == key,
                        onClick = { filter = key },
                        label = { Text(label) },
                    )
                }
            }
        }
        if (filtered.isEmpty()) {
            item { EmptyCard("No matching transactions.") }
        } else {
            items(filtered, key = { it.id }) { tx ->
                TransactionCard(tx = tx, onDelete = { onDeleteTx(tx.id) })
            }
        }
    }
}

@Composable
fun GoalsAndBudgetsTab(
    budgets: List<BudgetItem>,
    goals: List<SavingsGoalItem>,
    onCreateGoal: (String, String, String) -> Unit,
    onContribute: (String, String) -> Unit,
) {
    var contributingGoal by remember { mutableStateOf<SavingsGoalItem?>(null) }
    var contribAmount by remember { mutableStateOf("") }
    var showCreateGoal by remember { mutableStateOf(false) }
    var newGoalName by remember { mutableStateOf("") }
    var newGoalTarget by remember { mutableStateOf("") }
    var newGoalDate by remember { mutableStateOf("") }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Savings Goals", style = MaterialTheme.typography.titleMedium)
                OutlinedButton(
                    onClick = { showCreateGoal = true },
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("+ New Goal")
                }
            }
        }
        if (goals.isEmpty()) {
            item { EmptyCard("No active savings goals yet. Tap + New Goal to create one.") }
        } else {
            items(goals, key = { it.goalUid }) { g ->
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(g.name, fontWeight = FontWeight.SemiBold)
                            Text("${g.progressPct.toInt()}%", color = BrandPrimary, fontWeight = FontWeight.Bold)
                        }
                        LinearProgressIndicator(
                            progress = { (g.progressPct.toFloat() / 100f).coerceIn(0f, 1f) },
                            modifier = Modifier.fillMaxWidth().height(8.dp),
                            color = BrandPrimary,
                        )
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("Saved: ${formatInr(g.savedAmount)}", style = MaterialTheme.typography.labelMedium)
                            Text("Target: ${formatInr(g.targetAmount)}", style = MaterialTheme.typography.labelMedium)
                        }
                        OutlinedButton(
                            onClick = {
                                contribAmount = ""
                                contributingGoal = g
                            },
                            shape = RoundedCornerShape(8.dp),
                            modifier = Modifier.align(Alignment.End),
                        ) {
                            Text("+ Contribute")
                        }
                    }
                }
            }
        }

        item {
            Text("Monthly Budgets", style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 8.dp))
        }
        if (budgets.isEmpty()) {
            item { EmptyCard("No monthly budget set for the current month.") }
        } else {
            items(budgets, key = { it.category }) { b ->
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(b.category, fontWeight = FontWeight.SemiBold)
                            Text("${b.pct.toInt()}%", color = if (b.pct >= 100) ExpenseRed else BrandNavy, fontWeight = FontWeight.Bold)
                        }
                        LinearProgressIndicator(
                            progress = { (b.pct.toFloat() / 100f).coerceIn(0f, 1f) },
                            modifier = Modifier.fillMaxWidth().height(7.dp),
                            color = if (b.pct >= 100) ExpenseRed else BrandPrimary,
                        )
                        Text(
                            "Spent ${formatInr(b.spentAmount)} of ${formatInr(b.limitAmount)}",
                            style = MaterialTheme.typography.labelMedium,
                        )
                    }
                }
            }
        }
    }

    if (showCreateGoal) {
        AlertDialog(
            onDismissRequest = { showCreateGoal = false },
            title = { Text("New Savings Goal") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedTextField(
                        value = newGoalName,
                        onValueChange = { newGoalName = it },
                        label = { Text("Goal Name (e.g. Emergency Fund)") },
                        singleLine = true,
                    )
                    OutlinedTextField(
                        value = newGoalTarget,
                        onValueChange = { newGoalTarget = it },
                        label = { Text("Target Amount (₹)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        singleLine = true,
                    )
                    OutlinedTextField(
                        value = newGoalDate,
                        onValueChange = { newGoalDate = it },
                        label = { Text("Target Date (YYYY-MM-DD, optional)") },
                        singleLine = true,
                    )
                }
            },
            confirmButton = {
                Button(onClick = {
                    onCreateGoal(newGoalName, newGoalTarget, newGoalDate)
                    newGoalName = ""
                    newGoalTarget = ""
                    newGoalDate = ""
                    showCreateGoal = false
                }) { Text("Create") }
            },
            dismissButton = {
                TextButton(onClick = { showCreateGoal = false }) { Text("Cancel") }
            },
        )
    }

    if (contributingGoal != null) {
        AlertDialog(
            onDismissRequest = { contributingGoal = null },
            title = { Text("Contribute to ${contributingGoal?.name}") },
            text = {
                OutlinedTextField(
                    value = contribAmount,
                    onValueChange = { contribAmount = it },
                    label = { Text("Amount (₹)") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                )
            },
            confirmButton = {
                Button(onClick = {
                    val uid = contributingGoal?.goalUid ?: return@Button
                    onContribute(uid, contribAmount)
                    contributingGoal = null
                }) { Text("Save") }
            },
            dismissButton = {
                TextButton(onClick = { contributingGoal = null }) { Text("Cancel") }
            },
        )
    }
}

@Composable
fun IouTab(ious: List<IouItem>) {
    val totalLent = ious.filter { it.direction == "lent" }.sumOf { it.totalOutstanding }
    val totalBorrowed = ious.filter { it.direction == "borrowed" }.sumOf { it.totalOutstanding }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Receivable (Lent)", formatInr(totalLent), IncomeGreen, Modifier.weight(1f))
                KpiCard("Payable (Borrowed)", formatInr(totalBorrowed), ExpenseRed, Modifier.weight(1f))
            }
        }
        if (ious.isEmpty()) {
            item { EmptyCard("No IOU records yet.") }
        } else {
            items(ious, key = { it.iouUid }) { item ->
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Row(
                        Modifier.fillMaxWidth().padding(14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(item.counterpartyName, fontWeight = FontWeight.SemiBold)
                            Text(
                                "${item.direction.uppercase()} · ${item.status.replace('_', ' ')}",
                                style = MaterialTheme.typography.labelMedium,
                            )
                        }
                        Text(
                            formatInr(item.totalOutstanding),
                            fontWeight = FontWeight.Bold,
                            color = if (item.direction == "lent") IncomeGreen else ExpenseRed,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AddTransactionDialog(
    onDismiss: () -> Unit,
    onSave: (String, String, String, String, String) -> Unit,
) {
    var type by remember { mutableStateOf("expense") }
    var amount by remember { mutableStateOf("") }
    var category by remember { mutableStateOf("Groceries") }
    var catExpanded by remember { mutableStateOf(false) }
    var date by remember { mutableStateOf(LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE)) }
    var description by remember { mutableStateOf("") }

    val categories = if (type == "income") {
        listOf("Salary", "Freelance", "Business Income", "Rental Income", "Investments", "Dividends", "Interest", "Bonus", "Gifts", "Refunds", "Other Income")
    } else {
        listOf("Rent/EMI", "Groceries", "Dining Out", "Transportation", "Fuel", "Electricity Bill", "Water Bill", "Gas Cylinder", "Mobile Recharge", "Internet Bill", "Medical Expenses", "Entertainment", "Shopping", "Mutual Fund SIP", "Insurance Premium", "Travel", "Other Expenses")
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Add Transaction") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(
                        selected = type == "expense",
                        onClick = { type = "expense"; category = "Groceries" },
                        label = { Text("Expense") },
                    )
                    FilterChip(
                        selected = type == "income",
                        onClick = { type = "income"; category = "Salary" },
                        label = { Text("Income") },
                    )
                }
                OutlinedTextField(
                    value = amount,
                    onValueChange = { amount = it },
                    label = { Text("Amount (₹)") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                ExposedDropdownMenuBox(
                    expanded = catExpanded,
                    onExpandedChange = { catExpanded = !catExpanded },
                ) {
                    OutlinedTextField(
                        value = category,
                        onValueChange = {},
                        readOnly = true,
                        label = { Text("Category") },
                        trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = catExpanded) },
                        modifier = Modifier
                            .menuAnchor(MenuAnchorType.PrimaryNotEditable)
                            .fillMaxWidth(),
                    )
                    ExposedDropdownMenu(
                        expanded = catExpanded,
                        onDismissRequest = { catExpanded = false },
                    ) {
                        categories.forEach { opt ->
                            DropdownMenuItem(
                                text = { Text(opt) },
                                onClick = {
                                    category = opt
                                    catExpanded = false
                                },
                            )
                        }
                    }
                }
                OutlinedTextField(
                    value = date,
                    onValueChange = { date = it },
                    label = { Text("Date (YYYY-MM-DD)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = description,
                    onValueChange = { description = it },
                    label = { Text("Description") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onSave(type, amount, category, date, description) },
                colors = ButtonDefaults.buttonColors(containerColor = BrandPrimary),
            ) { Text("Save") }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        },
    )
}

@Composable
private fun KpiCard(title: String, value: String, accent: Color, modifier: Modifier = Modifier) {
    Card(
        modifier = modifier,
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
        border = BorderStroke(1.dp, BorderSubtle),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(title, style = MaterialTheme.typography.labelMedium)
            Text(value, style = MaterialTheme.typography.titleMedium, color = accent, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
private fun TransactionCard(tx: TransactionItem, onDelete: () -> Unit) {
    val isIncome = tx.type == "income"
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
        border = BorderStroke(1.dp, BorderSubtle),
    ) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(tx.description.ifBlank { tx.category }, fontWeight = FontWeight.SemiBold)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Surface(color = BrandTint, shape = RoundedCornerShape(999.dp)) {
                        Text(
                            tx.category,
                            style = MaterialTheme.typography.labelMedium,
                            color = BrandNavy,
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                        )
                    }
                    Text(tx.date, style = MaterialTheme.typography.labelMedium, color = TextSecondary)
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "${if (isIncome) "+" else "-"}${formatInr(tx.amount)}",
                    fontWeight = FontWeight.Bold,
                    color = if (isIncome) IncomeGreen else ExpenseRed,
                )
                IconButton(onClick = onDelete) {
                    Icon(Icons.Default.DeleteOutline, contentDescription = "Delete", tint = TextSecondary)
                }
            }
        }
    }
}

@Composable
private fun EmptyCard(text: String) {
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
        border = BorderStroke(1.dp, BorderSubtle),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Text(text, style = MaterialTheme.typography.bodyMedium, color = TextSecondary, modifier = Modifier.padding(18.dp))
    }
}
