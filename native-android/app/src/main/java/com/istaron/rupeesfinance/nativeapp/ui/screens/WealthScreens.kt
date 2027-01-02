package com.istaron.rupeesfinance.nativeapp.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.istaron.rupeesfinance.nativeapp.data.model.IouItem
import com.istaron.rupeesfinance.nativeapp.data.model.SavingsGoalItem
import com.istaron.rupeesfinance.nativeapp.ui.theme.BorderSubtle
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandNavy
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandTint
import com.istaron.rupeesfinance.nativeapp.ui.theme.ExpenseRed
import com.istaron.rupeesfinance.nativeapp.ui.theme.IncomeGreen
import com.istaron.rupeesfinance.nativeapp.ui.theme.SurfaceWhite

@Composable
fun SavingsGoalsScreen(
    goals: List<SavingsGoalItem>,
    onCreateGoal: (name: String, target: String, targetDate: String) -> Unit,
    onAddEntry: (goalUid: String, amount: String, entryType: String) -> Unit,
) {
    var showCreate by remember { mutableStateOf(false) }
    var goalName by remember { mutableStateOf("") }
    var goalTarget by remember { mutableStateOf("") }
    var goalDate by remember { mutableStateOf("") }

    var entryGoal by remember { mutableStateOf<SavingsGoalItem?>(null) }
    var entryType by remember { mutableStateOf("contribution") }
    var entryAmount by remember { mutableStateOf("") }

    val active = goals.filter { it.status == "active" || it.status == "overdue" }
    val totalSaved = active.sumOf { it.savedAmount }
    val totalTarget = active.sumOf { it.targetAmount }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Saved in Goals", formatInr(totalSaved), IncomeGreen, Modifier.weight(1f))
                KpiCard("Total Target", formatInr(totalTarget), BrandNavy, Modifier.weight(1f))
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text("Savings Goals (${goals.size})", style = MaterialTheme.typography.titleMedium)
                Button(onClick = { showCreate = true }, shape = RoundedCornerShape(8.dp)) { Text("+ New Goal") }
            }
        }
        if (goals.isEmpty()) {
            item { EmptyCard("No savings goals yet. Tap + New Goal to start your Emergency Fund, Laptop, or Travel bucket.") }
        } else {
            items(goals, key = { it.goalUid }) { g ->
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(g.name, fontWeight = FontWeight.SemiBold)
                            Text("${g.progressPct.toInt()}% · ${g.status.uppercase()}", color = BrandPrimary, fontWeight = FontWeight.Bold)
                        }
                        LinearProgressIndicator(
                            progress = { (g.progressPct.toFloat() / 100f).coerceIn(0f, 1f) },
                            modifier = Modifier.fillMaxWidth().height(8.dp),
                            color = BrandPrimary,
                        )
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("Saved: ${formatInr(g.savedAmount)}", style = MaterialTheme.typography.labelMedium)
                            Text("Remaining: ${formatInr(g.remainingAmount)}", style = MaterialTheme.typography.labelMedium)
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                            OutlinedButton(onClick = { entryType = "withdrawal"; entryAmount = ""; entryGoal = g }) { Text("- Withdraw") }
                            Button(onClick = { entryType = "contribution"; entryAmount = ""; entryGoal = g }) { Text("+ Contribute") }
                        }
                    }
                }
            }
        }
    }

    if (showCreate) {
        AlertDialog(
            onDismissRequest = { showCreate = false },
            title = { Text("Create Savings Goal") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedTextField(value = goalName, onValueChange = { goalName = it }, label = { Text("Goal Name") }, singleLine = true)
                    OutlinedTextField(
                        value = goalTarget,
                        onValueChange = { goalTarget = it },
                        label = { Text("Target Amount (₹)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        singleLine = true,
                    )
                    OutlinedTextField(value = goalDate, onValueChange = { goalDate = it }, label = { Text("Target Date (YYYY-MM-DD)") }, singleLine = true)
                }
            },
            confirmButton = {
                Button(onClick = {
                    onCreateGoal(goalName, goalTarget, goalDate)
                    goalName = ""; goalTarget = ""; goalDate = ""; showCreate = false
                }) { Text("Create") }
            },
            dismissButton = { TextButton(onClick = { showCreate = false }) { Text("Cancel") } },
        )
    }

    if (entryGoal != null) {
        AlertDialog(
            onDismissRequest = { entryGoal = null },
            title = { Text("${if (entryType == "withdrawal") "Withdraw from" else "Contribute to"} ${entryGoal?.name}") },
            text = {
                OutlinedTextField(
                    value = entryAmount,
                    onValueChange = { entryAmount = it },
                    label = { Text("Amount (₹)") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                )
            },
            confirmButton = {
                Button(onClick = {
                    val uid = entryGoal?.goalUid ?: return@Button
                    onAddEntry(uid, entryAmount, entryType)
                    entryGoal = null
                }) { Text("Save") }
            },
            dismissButton = { TextButton(onClick = { entryGoal = null }) { Text("Cancel") } },
        )
    }
}

@Composable
fun IouLedgerScreen(
    ious: List<IouItem>,
    onCreateIou: (direction: String, name: String, email: String, amount: String, repaymentDate: String) -> Unit,
    onAddRepayment: (iouUid: String, amount: String) -> Unit,
    onResendVerification: (iouUid: String) -> Unit,
) {
    var filter by remember { mutableStateOf("all") }
    var showCreateDir by remember { mutableStateOf<String?>(null) }
    var cpName by remember { mutableStateOf("") }
    var cpEmail by remember { mutableStateOf("") }
    var cpAmount by remember { mutableStateOf("") }
    var cpDate by remember { mutableStateOf("") }

    var repayItem by remember { mutableStateOf<IouItem?>(null) }
    var repayAmt by remember { mutableStateOf("") }

    val totalReceivable = ious.filter { it.direction == "lent" && it.status != "settled" }.sumOf { it.totalOutstanding }
    val totalPayable = ious.filter { it.direction == "borrowed" && it.status != "settled" }.sumOf { it.totalOutstanding }

    val filtered = remember(ious, filter) {
        when (filter) {
            "lent" -> ious.filter { it.direction == "lent" }
            "borrowed" -> ious.filter { it.direction == "borrowed" }
            "pending" -> ious.filter { it.status == "pending_verification" }
            "settled" -> ious.filter { it.status == "settled" }
            else -> ious
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Receivable (Lent)", formatInr(totalReceivable), IncomeGreen, Modifier.weight(1f))
                KpiCard("Payable (Borrowed)", formatInr(totalPayable), ExpenseRed, Modifier.weight(1f))
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { showCreateDir = "lent" }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(8.dp)) { Text("+ Lend Money") }
                OutlinedButton(onClick = { showCreateDir = "borrowed" }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(8.dp)) { Text("+ Borrow") }
            }
        }
        item {
            Row(
                Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                listOf("all" to "All", "lent" to "Lent", "borrowed" to "Borrowed", "pending" to "Pending", "settled" to "Settled").forEach { (k, label) ->
                    FilterChip(selected = filter == k, onClick = { filter = k }, label = { Text(label) })
                }
            }
        }
        if (filtered.isEmpty()) {
            item { EmptyCard("No IOU records in this filter.") }
        } else {
            items(filtered, key = { it.iouUid }) { item ->
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(item.counterpartyName, fontWeight = FontWeight.SemiBold)
                                Surface(color = BrandTint, shape = RoundedCornerShape(999.dp)) {
                                    Text(
                                        "${item.direction.uppercase()} · ${item.status.replace('_', ' ')}",
                                        style = MaterialTheme.typography.labelMedium,
                                        color = BrandNavy,
                                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                                    )
                                }
                            }
                            Text(
                                formatInr(item.totalOutstanding),
                                fontWeight = FontWeight.Bold,
                                color = if (item.direction == "lent") IncomeGreen else ExpenseRed,
                            )
                        }
                        if (item.status != "settled") {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                                if (item.status == "pending_verification") {
                                    OutlinedButton(onClick = { onResendVerification(item.iouUid) }) { Text("Resend Email") }
                                }
                                if (item.totalOutstanding > 0) {
                                    Button(onClick = { repayAmt = ""; repayItem = item }) { Text("Record Repayment") }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showCreateDir != null) {
        val dir = showCreateDir!!
        AlertDialog(
            onDismissRequest = { showCreateDir = null },
            title = { Text(if (dir == "lent") "Lend Money (IOU)" else "Borrow Money (IOU)") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(value = cpName, onValueChange = { cpName = it }, label = { Text("Person's Full Name") }, singleLine = true)
                    OutlinedTextField(
                        value = cpEmail,
                        onValueChange = { cpEmail = it },
                        label = { Text("Person's Email (for verification)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                        singleLine = true,
                    )
                    OutlinedTextField(
                        value = cpAmount,
                        onValueChange = { cpAmount = it },
                        label = { Text("Principal Amount (₹)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        singleLine = true,
                    )
                    OutlinedTextField(value = cpDate, onValueChange = { cpDate = it }, label = { Text("Expected Repayment (YYYY-MM-DD)") }, singleLine = true)
                }
            },
            confirmButton = {
                Button(onClick = {
                    onCreateIou(dir, cpName, cpEmail, cpAmount, cpDate)
                    cpName = ""; cpEmail = ""; cpAmount = ""; cpDate = ""; showCreateDir = null
                }) { Text("Save & Send Verification") }
            },
            dismissButton = { TextButton(onClick = { showCreateDir = null }) { Text("Cancel") } },
        )
    }

    if (repayItem != null) {
        AlertDialog(
            onDismissRequest = { repayItem = null },
            title = { Text("Record Repayment · ${repayItem?.counterpartyName}") },
            text = {
                OutlinedTextField(
                    value = repayAmt,
                    onValueChange = { repayAmt = it },
                    label = { Text("Repayment Amount (₹)") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                )
            },
            confirmButton = {
                Button(onClick = {
                    val uid = repayItem?.iouUid ?: return@Button
                    onAddRepayment(uid, repayAmt)
                    repayItem = null
                }) { Text("Record") }
            },
            dismissButton = { TextButton(onClick = { repayItem = null }) { Text("Cancel") } },
        )
    }
}
