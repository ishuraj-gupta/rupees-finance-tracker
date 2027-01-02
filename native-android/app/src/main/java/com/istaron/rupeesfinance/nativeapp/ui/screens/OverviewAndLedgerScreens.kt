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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Repeat
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import com.istaron.rupeesfinance.nativeapp.data.model.DashboardStats
import com.istaron.rupeesfinance.nativeapp.data.model.ImportRowItem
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
fun KpiCard(title: String, value: String, accent: Color, modifier: Modifier = Modifier) {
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
fun EmptyCard(text: String) {
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
        border = BorderStroke(1.dp, BorderSubtle),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Text(text, style = MaterialTheme.typography.bodyMedium, color = TextSecondary, modifier = Modifier.padding(18.dp))
    }
}

@Composable
fun OverviewTab(
    stats: DashboardStats,
    recent: List<TransactionItem>,
    goals: List<SavingsGoalItem>,
    ious: List<IouItem>,
    onEditTx: (TransactionItem) -> Unit,
    onRepeatTx: (TransactionItem) -> Unit,
    onDeleteTx: (Int) -> Unit,
) {
    val activeGoal = goals.firstOrNull { it.status == "active" }
    val pendingIous = ious.count { it.status == "pending_verification" }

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
                KpiCard("GST Recorded", formatInr(stats.gstPaid), BrandPrimary, Modifier.weight(1f))
            }
        }
        if (activeGoal != null || pendingIous > 0) {
            item {
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = BrandTint),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        if (activeGoal != null) {
                            Text(
                                "Top Goal: ${activeGoal.name} — ${activeGoal.progressPct.toInt()}% (${formatInr(activeGoal.savedAmount)} / ${formatInr(activeGoal.targetAmount)})",
                                style = MaterialTheme.typography.bodyMedium,
                                color = BrandNavy,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                        if (pendingIous > 0) {
                            Text(
                                "$pendingIous IOU verification(s) awaiting counterparty response",
                                style = MaterialTheme.typography.labelMedium,
                                color = BrandNavy,
                            )
                        }
                    }
                }
            }
        }
        item {
            Text("Recent Transactions (${stats.transactionCount})", style = MaterialTheme.typography.titleMedium)
        }
        if (recent.isEmpty()) {
            item { EmptyCard("No transactions yet. Tap + to add your first income or expense.") }
        } else {
            items(recent.take(5), key = { it.id }) { tx ->
                TransactionCard(
                    tx = tx,
                    onEdit = { onEditTx(tx) },
                    onRepeat = { onRepeatTx(tx) },
                    onDelete = { onDeleteTx(tx.id) },
                )
            }
        }
    }
}

@Composable
fun TransactionsTab(
    transactions: List<TransactionItem>,
    onPickStatementFile: () -> Unit,
    onEditTx: (TransactionItem) -> Unit,
    onRepeatTx: (TransactionItem) -> Unit,
    onDeleteTx: (Int) -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var filter by remember { mutableStateOf("all") }

    val filtered = remember(transactions, query, filter) {
        transactions.filter { tx ->
            val matchType = filter == "all" || tx.type == filter
            val q = query.trim().lowercase()
            val matchQuery = q.isEmpty() || tx.description.lowercase().contains(q) || tx.category.lowercase().contains(q)
            matchType && matchQuery
        }
    }
    val totalFiltered = remember(filtered) { filtered.sumOf { if (it.type == "income") it.amount else -it.amount } }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text("Ledger (${filtered.size})", style = MaterialTheme.typography.titleMedium)
                OutlinedButton(onClick = onPickStatementFile, shape = RoundedCornerShape(8.dp)) {
                    Icon(Icons.Default.Download, contentDescription = null, modifier = Modifier.padding(end = 4.dp))
                    Text("Import CSV/XLSX")
                }
            }
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                label = { Text("Search description or category") },
                singleLine = true,
                shape = RoundedCornerShape(10.dp),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(8.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("all" to "All", "income" to "Income", "expense" to "Expense").forEach { (key, label) ->
                        FilterChip(selected = filter == key, onClick = { filter = key }, label = { Text(label) })
                    }
                }
                Text(
                    "Net: ${formatInr(totalFiltered)}",
                    style = MaterialTheme.typography.labelMedium,
                    color = if (totalFiltered >= 0) IncomeGreen else ExpenseRed,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }
        if (filtered.isEmpty()) {
            item { EmptyCard("No matching transactions.") }
        } else {
            items(filtered, key = { it.id }) { tx ->
                TransactionCard(
                    tx = tx,
                    onEdit = { onEditTx(tx) },
                    onRepeat = { onRepeatTx(tx) },
                    onDelete = { onDeleteTx(tx.id) },
                )
            }
        }
    }
}

@Composable
private fun TransactionCard(
    tx: TransactionItem,
    onEdit: () -> Unit,
    onRepeat: () -> Unit,
    onDelete: () -> Unit,
) {
    val isIncome = tx.type == "income"
    Card(
        shape = RoundedCornerShape(12.dp),
        colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
        border = BorderStroke(1.dp, BorderSubtle),
    ) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp)) {
            Row(
                Modifier.fillMaxWidth(),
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
                Text(
                    "${if (isIncome) "+" else "-"}${formatInr(tx.amount)}",
                    fontWeight = FontWeight.Bold,
                    color = if (isIncome) IncomeGreen else ExpenseRed,
                )
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                IconButton(onClick = onRepeat) { Icon(Icons.Default.Repeat, contentDescription = "Repeat", tint = TextSecondary) }
                IconButton(onClick = onEdit) { Icon(Icons.Default.Edit, contentDescription = "Edit", tint = TextSecondary) }
                IconButton(onClick = onDelete) { Icon(Icons.Default.DeleteOutline, contentDescription = "Delete", tint = TextSecondary) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AddOrEditTransactionDialog(
    initial: TransactionItem? = null,
    isRepeat: Boolean = false,
    onDismiss: () -> Unit,
    onSave: (editId: Int?, type: String, amount: String, category: String, date: String, description: String) -> Unit,
) {
    var type by remember { mutableStateOf(initial?.type ?: "expense") }
    var amount by remember { mutableStateOf(if (initial != null) initial.amount.toString() else "") }
    var category by remember { mutableStateOf(initial?.category ?: "Groceries") }
    var catExpanded by remember { mutableStateOf(false) }
    var date by remember {
        mutableStateOf(
            if (initial != null && !isRepeat) initial.date
            else LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE),
        )
    }
    var description by remember { mutableStateOf(initial?.description ?: "") }

    val categories = if (type == "income") {
        listOf("Salary", "Freelance", "Business Income", "Rental Income", "Investments", "Dividends", "Interest", "Bonus", "Gifts", "Refunds", "Other Income")
    } else {
        listOf("Rent/EMI", "Groceries", "Dining Out", "Transportation", "Fuel", "Electricity Bill", "Water Bill", "Gas Cylinder", "Mobile Recharge", "Internet Bill", "Medical Expenses", "Entertainment", "Shopping", "Mutual Fund SIP", "Insurance Premium", "Travel", "Other Expenses")
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Text(
                when {
                    initial != null && !isRepeat -> "Edit Transaction"
                    isRepeat -> "Repeat Transaction"
                    else -> "Add Transaction"
                },
            )
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(selected = type == "expense", onClick = { type = "expense"; category = "Groceries" }, label = { Text("Expense") })
                    FilterChip(selected = type == "income", onClick = { type = "income"; category = "Salary" }, label = { Text("Income") })
                }
                OutlinedTextField(
                    value = amount,
                    onValueChange = { amount = it },
                    label = { Text("Amount (₹)") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                ExposedDropdownMenuBox(expanded = catExpanded, onExpandedChange = { catExpanded = !catExpanded }) {
                    OutlinedTextField(
                        value = category,
                        onValueChange = {},
                        readOnly = true,
                        label = { Text("Category") },
                        trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = catExpanded) },
                        modifier = Modifier.menuAnchor(MenuAnchorType.PrimaryNotEditable).fillMaxWidth(),
                    )
                    ExposedDropdownMenu(expanded = catExpanded, onDismissRequest = { catExpanded = false }) {
                        categories.forEach { opt ->
                            DropdownMenuItem(text = { Text(opt) }, onClick = { category = opt; catExpanded = false })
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
                onClick = { onSave(if (initial != null && !isRepeat) initial.id else null, type, amount, category, date, description) },
                colors = ButtonDefaults.buttonColors(containerColor = BrandPrimary),
            ) { Text("Save") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
fun StatementImportDialog(
    rows: List<ImportRowItem>,
    onToggleRow: (Int) -> Unit,
    onCommit: () -> Unit,
    onDismiss: () -> Unit,
) {
    val selectedCount = rows.count { it.selected }
    val dupCount = rows.count { it.isDuplicate }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Statement Import Preview") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    "Found ${rows.size} rows ($dupCount duplicates unchecked).",
                    style = MaterialTheme.typography.labelMedium,
                )
                LazyColumn(modifier = Modifier.fillMaxWidth().heightIn(max = 300.dp)) {
                    items(rows.size) { idx ->
                        val r = rows[idx]
                        Row(
                            Modifier.fillMaxWidth().padding(vertical = 4.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(checked = r.selected, onCheckedChange = { onToggleRow(idx) })
                            Column(Modifier.weight(1f)) {
                                Text(r.description, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
                                Text(
                                    "${r.date} · ${r.category}${if (r.isDuplicate) " · Duplicate" else ""}",
                                    style = MaterialTheme.typography.labelMedium,
                                )
                            }
                            Text(
                                "${if (r.type == "income") "+" else "-"}${formatInr(r.amount)}",
                                fontWeight = FontWeight.Bold,
                                color = if (r.type == "income") IncomeGreen else ExpenseRed,
                            )
                        }
                    }
                }
            }
        },
        confirmButton = {
            Button(onClick = onCommit, enabled = selectedCount > 0) {
                Text("Import ($selectedCount)")
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}
