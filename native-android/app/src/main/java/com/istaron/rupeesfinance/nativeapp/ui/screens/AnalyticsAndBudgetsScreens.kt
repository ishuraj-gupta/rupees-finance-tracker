package com.istaron.rupeesfinance.nativeapp.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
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
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.istaron.rupeesfinance.nativeapp.data.model.AnalyticsData
import com.istaron.rupeesfinance.nativeapp.data.model.BudgetItem
import com.istaron.rupeesfinance.nativeapp.ui.theme.BorderSubtle
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandNavy
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.ExpenseRed
import com.istaron.rupeesfinance.nativeapp.ui.theme.IncomeGreen
import com.istaron.rupeesfinance.nativeapp.ui.theme.SurfaceWhite
import com.istaron.rupeesfinance.nativeapp.ui.theme.TextSecondary
import java.time.LocalDate

@Composable
fun AnalyticsTab(
    data: AnalyticsData,
    selectedPeriod: String,
    includeFuture: Boolean,
    onChangeOptions: (period: String, includeFuture: Boolean) -> Unit,
) {
    val periods = listOf("weekly" to "Weekly", "monthly" to "Monthly", "yearly" to "Yearly")

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                periods.forEachIndexed { idx, (key, label) ->
                    SegmentedButton(
                        selected = selectedPeriod == key,
                        onClick = { onChangeOptions(key, includeFuture) },
                        shape = SegmentedButtonDefaults.itemShape(idx, periods.size),
                        label = { Text(label) },
                    )
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(
                    checked = includeFuture,
                    onCheckedChange = { onChangeOptions(selectedPeriod, it) },
                )
                Text("+ Future Projection", style = MaterialTheme.typography.bodyMedium)
            }
        }

        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                KpiCard("Period Income", formatInr(data.periodIncome), IncomeGreen, Modifier.weight(1f))
                KpiCard("Avg Daily Spend", formatInr(data.avgDailySpend), ExpenseRed, Modifier.weight(1f))
            }
        }

        item {
            Card(
                shape = RoundedCornerShape(12.dp),
                colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                border = BorderStroke(1.dp, BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("Running Balance Trend", fontWeight = FontWeight.SemiBold)
                        Text(formatInr(data.endingBalance), fontWeight = FontWeight.Bold, color = BrandNavy)
                    }
                    BalanceLineChart(
                        balances = data.balances,
                        projected = data.projectedBalances,
                        modifier = Modifier.fillMaxWidth().height(160.dp),
                    )
                    if (data.dates.isNotEmpty()) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(data.dates.first(), style = MaterialTheme.typography.labelMedium)
                            Text(data.dates.last(), style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }
            }
        }

        if (data.categoryBreakdown.isNotEmpty()) {
            item { Text("Top Expense Categories", style = MaterialTheme.typography.titleMedium) }
            items(data.categoryBreakdown) { cat ->
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(cat.category, fontWeight = FontWeight.Medium)
                            Text("${formatInr(cat.amount)} (${cat.pct}%)", color = BrandNavy, fontWeight = FontWeight.SemiBold)
                        }
                        LinearProgressIndicator(
                            progress = { (cat.pct.toFloat() / 100f).coerceIn(0f, 1f) },
                            modifier = Modifier.fillMaxWidth().height(6.dp),
                            color = BrandPrimary,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun BalanceLineChart(
    balances: List<Double>,
    projected: List<Double?>,
    modifier: Modifier = Modifier,
) {
    Canvas(modifier = modifier) {
        val allVals = (balances + projected.filterNotNull())
        if (allVals.size < 2) return@Canvas
        val minVal = allVals.min()
        val maxVal = allVals.max()
        val span = (maxVal - minVal).takeIf { it > 0.0 } ?: 1.0
        val w = size.width
        val h = size.height
        val count = balances.size.coerceAtLeast(2)

        fun pointAt(idx: Int, v: Double): Offset {
            val x = (idx.toFloat() / (count - 1).toFloat()) * w
            val normY = ((v - minVal) / span).toFloat()
            val y = h - (normY * (h * 0.84f) + h * 0.08f)
            return Offset(x, y)
        }

        // Zero baseline if visible
        if (minVal < 0 && maxVal > 0) {
            val zeroY = pointAt(0, 0.0).y
            drawLine(BorderSubtle, Offset(0f, zeroY), Offset(w, zeroY), strokeWidth = 2f)
        }

        val path = Path()
        balances.forEachIndexed { idx, v ->
            val p = pointAt(idx, v)
            if (idx == 0) path.moveTo(p.x, p.y) else path.lineTo(p.x, p.y)
        }
        drawPath(path, color = BrandNavy, style = Stroke(width = 5f, cap = StrokeCap.Round))

        if (projected.size == balances.size) {
            val projPath = Path()
            var started = false
            projected.forEachIndexed { idx, v ->
                if (v != null) {
                    val p = pointAt(idx, v)
                    if (!started) {
                        projPath.moveTo(p.x, p.y)
                        started = true
                    } else {
                        projPath.lineTo(p.x, p.y)
                    }
                }
            }
            if (started) {
                drawPath(projPath, color = Color(0xFF0284C7), style = Stroke(width = 4f, cap = StrokeCap.Round))
            }
        }
    }
}

@Composable
fun BudgetsTab(
    budgets: List<BudgetItem>,
    onSetupBudget: (income: String, savingsPct: String) -> Unit,
    onEditCategory: (category: String, limit: String) -> Unit,
) {
    var showSetup by remember { mutableStateOf(false) }
    var incomeText by remember { mutableStateOf("50000") }
    var savingsPct by remember { mutableStateOf("20") }
    var editingCat by remember { mutableStateOf<BudgetItem?>(null) }
    var editLimit by remember { mutableStateOf("") }

    val today = remember { LocalDate.now() }
    val daysRemaining = remember(today) { (today.lengthOfMonth() - today.dayOfMonth + 1).coerceAtLeast(1) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text("Monthly Budgets", style = MaterialTheme.typography.titleMedium)
                Button(onClick = { showSetup = true }, shape = RoundedCornerShape(8.dp)) {
                    Text(if (budgets.isEmpty()) "Setup Plan" else "Regenerate")
                }
            }
        }
        if (budgets.isEmpty()) {
            item { EmptyCard("No monthly budget plan yet. Tap Setup Plan to allocate categories from your monthly income.") }
        } else {
            items(budgets, key = { it.category }) { b ->
                val barColor = when {
                    b.pct >= 100 -> ExpenseRed
                    b.pct >= 85 -> Color(0xFFD97706)
                    else -> BrandPrimary
                }
                val perDayLeft = (b.remainingAmount / daysRemaining).coerceAtLeast(0.0)
                Card(
                    shape = RoundedCornerShape(12.dp),
                    colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
                    border = BorderStroke(1.dp, BorderSubtle),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Text(b.category, fontWeight = FontWeight.SemiBold)
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text("${b.pct.toInt()}%", color = barColor, fontWeight = FontWeight.Bold)
                                OutlinedButton(
                                    onClick = {
                                        editingCat = b
                                        editLimit = b.limitAmount.toInt().toString()
                                    },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                ) { Text("Edit") }
                            }
                        }
                        LinearProgressIndicator(
                            progress = { (b.pct.toFloat() / 100f).coerceIn(0f, 1f) },
                            modifier = Modifier.fillMaxWidth().height(8.dp),
                            color = barColor,
                        )
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("Spent ${formatInr(b.spentAmount)} / ${formatInr(b.limitAmount)}", style = MaterialTheme.typography.labelMedium)
                            Text("${formatInr(perDayLeft)}/day left (${daysRemaining}d)", style = MaterialTheme.typography.labelMedium, color = TextSecondary)
                        }
                    }
                }
            }
        }
    }

    if (showSetup) {
        AlertDialog(
            onDismissRequest = { showSetup = false },
            title = { Text("Generate Monthly Budget") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedTextField(
                        value = incomeText,
                        onValueChange = { incomeText = it },
                        label = { Text("Monthly Income (₹)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        singleLine = true,
                    )
                    OutlinedTextField(
                        value = savingsPct,
                        onValueChange = { savingsPct = it },
                        label = { Text("Savings Target (%)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        singleLine = true,
                    )
                }
            },
            confirmButton = {
                Button(onClick = { onSetupBudget(incomeText, savingsPct); showSetup = false }) { Text("Generate Plan") }
            },
            dismissButton = { TextButton(onClick = { showSetup = false }) { Text("Cancel") } },
        )
    }

    if (editingCat != null) {
        AlertDialog(
            onDismissRequest = { editingCat = null },
            title = { Text("Edit ${editingCat?.category} Limit") },
            text = {
                OutlinedTextField(
                    value = editLimit,
                    onValueChange = { editLimit = it },
                    label = { Text("Monthly Limit (₹)") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                )
            },
            confirmButton = {
                Button(onClick = {
                    val cat = editingCat?.category ?: return@Button
                    onEditCategory(cat, editLimit)
                    editingCat = null
                }) { Text("Save") }
            },
            dismissButton = { TextButton(onClick = { editingCat = null }) { Text("Cancel") } },
        )
    }
}
