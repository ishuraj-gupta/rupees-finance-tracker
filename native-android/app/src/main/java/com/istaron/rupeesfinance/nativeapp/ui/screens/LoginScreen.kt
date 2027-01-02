package com.istaron.rupeesfinance.nativeapp.ui.screens

import android.util.Base64
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import coil.ImageLoader
import coil.compose.rememberAsyncImagePainter
import coil.decode.SvgDecoder
import coil.request.ImageRequest
import com.istaron.rupeesfinance.nativeapp.data.model.CaptchaChallenge
import com.istaron.rupeesfinance.nativeapp.data.model.PendingOtpFlow
import com.istaron.rupeesfinance.nativeapp.ui.theme.BorderSubtle
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandNavy
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.BrandTint
import com.istaron.rupeesfinance.nativeapp.ui.theme.ExpenseBg
import com.istaron.rupeesfinance.nativeapp.ui.theme.ExpenseRed
import com.istaron.rupeesfinance.nativeapp.ui.theme.SlateBg
import com.istaron.rupeesfinance.nativeapp.ui.theme.SurfaceWhite
import com.istaron.rupeesfinance.nativeapp.ui.theme.TextPrimary
import com.istaron.rupeesfinance.nativeapp.ui.theme.TextSecondary

@Composable
fun LoginScreen(
    googleConfigured: Boolean,
    captcha: CaptchaChallenge,
    pendingOtp: PendingOtpFlow?,
    loading: Boolean,
    error: String?,
    onGoogleAuthClick: (intent: String) -> Unit,
    onRefreshCaptcha: () -> Unit,
    onLogin: (String, String, String) -> Unit,
    onRegister: (String, String, String, String) -> Unit,
    onVerifyOtp: (String) -> Unit,
    onResendOtp: () -> Unit,
    onCancelOtp: () -> Unit,
) {
    var isRegister by remember { mutableStateOf(false) }
    var username by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var identifier by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var captchaAnswer by remember { mutableStateOf("") }
    var otpCode by remember { mutableStateOf("") }
    var showPassword by remember { mutableStateOf(false) }

    val context = LocalContext.current
    val svgLoader = remember(context) {
        ImageLoader.Builder(context)
            .components { add(SvgDecoder.Factory()) }
            .build()
    }
    val svgBytes = remember(captcha.svgDataUri) {
        val marker = "base64,"
        val idx = captcha.svgDataUri.indexOf(marker)
        if (idx >= 0) {
            runCatching { Base64.decode(captcha.svgDataUri.substring(idx + marker.length), Base64.DEFAULT) }.getOrNull()
        } else {
            null
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(SlateBg)
            .padding(20.dp),
        contentAlignment = Alignment.Center,
    ) {
        Card(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState()),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = SurfaceWhite),
            elevation = CardDefaults.cardElevation(defaultElevation = 2.dp),
        ) {
            Column(
                modifier = Modifier.padding(22.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Surface(
                        color = BrandNavy,
                        shape = RoundedCornerShape(10.dp),
                        modifier = Modifier.size(38.dp),
                    ) {
                        Box(contentAlignment = Alignment.Center) {
                            Text("₹", color = Color.White, fontWeight = FontWeight.Bold)
                        }
                    }
                    Column {
                        Text("Rupees Finance", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                        Text(
                            when {
                                pendingOtp != null -> "Verify your email address"
                                isRegister -> "Create your free INR account"
                                else -> "Sign in to your account"
                            },
                            style = MaterialTheme.typography.labelMedium,
                        )
                    }
                }

                if (!error.isNullOrBlank()) {
                    Surface(
                        color = ExpenseBg,
                        shape = RoundedCornerShape(10.dp),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = error,
                            color = ExpenseRed,
                            style = MaterialTheme.typography.bodyMedium,
                            modifier = Modifier.padding(12.dp),
                        )
                    }
                }

                if (pendingOtp != null) {
                    Surface(
                        color = BrandTint,
                        shape = RoundedCornerShape(10.dp),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = pendingOtp.message,
                            color = BrandNavy,
                            style = MaterialTheme.typography.bodyMedium,
                            modifier = Modifier.padding(12.dp),
                        )
                    }
                    OutlinedTextField(
                        value = otpCode,
                        onValueChange = { if (it.length <= 6) otpCode = it },
                        label = { Text("6-digit Email OTP") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        shape = RoundedCornerShape(10.dp),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = { onVerifyOtp(otpCode) },
                        enabled = !loading && otpCode.length >= 6,
                        shape = RoundedCornerShape(10.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = BrandPrimary),
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                    ) {
                        if (loading) CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        else Text("Verify & Create Account", fontWeight = FontWeight.SemiBold)
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        TextButton(onClick = onResendOtp) { Text("Resend OTP") }
                        TextButton(onClick = onCancelOtp) { Text("Back") }
                    }
                } else {
                    SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                        SegmentedButton(
                            selected = !isRegister,
                            onClick = { isRegister = false },
                            shape = SegmentedButtonDefaults.itemShape(index = 0, count = 2),
                            label = { Text("Sign In") },
                        )
                        SegmentedButton(
                            selected = isRegister,
                            onClick = { isRegister = true },
                            shape = SegmentedButtonDefaults.itemShape(index = 1, count = 2),
                            label = { Text("Create Account") },
                        )
                    }

                    if (googleConfigured) {
                        OutlinedButton(
                            onClick = { onGoogleAuthClick(if (isRegister) "register" else "login") },
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, BorderSubtle),
                            modifier = Modifier.fillMaxWidth().height(46.dp),
                        ) {
                            Text(
                                "G  Continue with Google",
                                color = TextPrimary,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                            HorizontalDivider(Modifier.weight(1f), color = BorderSubtle)
                            Text(
                                if (isRegister) "  or create with email  " else "  or sign in with email  ",
                                style = MaterialTheme.typography.labelMedium,
                                color = TextSecondary,
                            )
                            HorizontalDivider(Modifier.weight(1f), color = BorderSubtle)
                        }
                    }

                    if (isRegister) {
                        OutlinedTextField(
                            value = username,
                            onValueChange = { username = it },
                            label = { Text("Username") },
                            singleLine = true,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = email,
                            onValueChange = { email = it },
                            label = { Text("Email address") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    } else {
                        OutlinedTextField(
                            value = identifier,
                            onValueChange = { identifier = it },
                            label = { Text("Email or Username") },
                            singleLine = true,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }

                    OutlinedTextField(
                        value = password,
                        onValueChange = { password = it },
                        label = { Text("Password") },
                        singleLine = true,
                        shape = RoundedCornerShape(10.dp),
                        visualTransformation = if (showPassword) VisualTransformation.None else PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                        trailingIcon = {
                            IconButton(onClick = { showPassword = !showPassword }) {
                                Icon(
                                    imageVector = if (showPassword) Icons.Default.VisibilityOff else Icons.Default.Visibility,
                                    contentDescription = "Toggle password",
                                )
                            }
                        },
                        modifier = Modifier.fillMaxWidth(),
                    )

                    if (captcha.enabled && svgBytes != null) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .border(1.dp, BorderSubtle, RoundedCornerShape(10.dp))
                                .padding(8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            val painter = rememberAsyncImagePainter(
                                model = ImageRequest.Builder(context).data(svgBytes).build(),
                                imageLoader = svgLoader,
                            )
                            Image(
                                painter = painter,
                                contentDescription = "Security CAPTCHA",
                                modifier = Modifier
                                    .height(46.dp)
                                    .weight(1f)
                                    .clip(RoundedCornerShape(8.dp)),
                            )
                            IconButton(onClick = onRefreshCaptcha) {
                                Icon(Icons.Default.Refresh, contentDescription = "Refresh CAPTCHA", tint = TextSecondary)
                            }
                        }

                        OutlinedTextField(
                            value = captchaAnswer,
                            onValueChange = { captchaAnswer = it.uppercase() },
                            label = { Text("5-char security code") },
                            singleLine = true,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }

                    Spacer(Modifier.height(2.dp))

                    Button(
                        onClick = {
                            if (isRegister) onRegister(username, email, password, captchaAnswer)
                            else onLogin(identifier, password, captchaAnswer)
                        },
                        enabled = !loading,
                        shape = RoundedCornerShape(10.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = BrandPrimary),
                        modifier = Modifier.fillMaxWidth().height(48.dp),
                    ) {
                        if (loading) {
                            CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                        } else {
                            Text(if (isRegister) "Get Started — Free" else "Sign In", fontWeight = FontWeight.SemiBold)
                        }
                    }
                }
            }
        }
    }
}
