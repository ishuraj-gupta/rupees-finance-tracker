package com.istaron.rupeesfinance;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageInfo;
import androidx.annotation.NonNull;
import androidx.biometric.BiometricManager;
import androidx.biometric.BiometricPrompt;
import androidx.core.content.ContextCompat;
import androidx.core.content.pm.PackageInfoCompat;

import com.android.billingclient.api.BillingClient;
import com.android.billingclient.api.BillingClientStateListener;
import com.android.billingclient.api.BillingFlowParams;
import com.android.billingclient.api.BillingResult;
import com.android.billingclient.api.PendingPurchasesParams;
import com.android.billingclient.api.ProductDetails;
import com.android.billingclient.api.Purchase;
import com.android.billingclient.api.PurchasesUpdatedListener;
import com.android.billingclient.api.QueryProductDetailsParams;
import com.android.billingclient.api.QueryPurchasesParams;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.util.Collections;
import java.util.List;
import java.util.concurrent.Executor;

/**
 * First-party Capacitor native bridge providing:
 * - AndroidX Biometric authentication gate
 * - Google Play Billing Library 8.0.0 subscription purchase and restore
 * - Native share sheet & build metadata
 */
@CapacitorPlugin(name = "RupeesNative")
public class RupeesNativePlugin extends Plugin implements PurchasesUpdatedListener {

    private BillingClient billingClient;
    private PluginCall activePurchaseCall;

    private synchronized BillingClient ensureBillingClient() {
        if (billingClient == null) {
            billingClient = BillingClient.newBuilder(getContext())
                .setListener(this)
                .enablePendingPurchases(
                    PendingPurchasesParams.newBuilder().enableOneTimeProducts().enablePrepaidPlans().build()
                )
                .build();
        }
        return billingClient;
    }

    @PluginMethod
    public void getAppInfo(PluginCall call) {
        JSObject ret = new JSObject();
        ret.put("packageName", getContext().getPackageName());
        try {
            PackageInfo pInfo = getContext().getPackageManager().getPackageInfo(getContext().getPackageName(), 0);
            ret.put("versionName", pInfo.versionName != null ? pInfo.versionName : "2.0.0");
            ret.put("versionCode", PackageInfoCompat.getLongVersionCode(pInfo));
        } catch (Exception e) {
            ret.put("versionName", "2.0.0");
            ret.put("versionCode", 1);
        }
        call.resolve(ret);
    }

    @PluginMethod
    public void isBiometricAvailable(PluginCall call) {
        BiometricManager bm = BiometricManager.from(getContext());
        int canAuth = bm.canAuthenticate(
            BiometricManager.Authenticators.BIOMETRIC_STRONG | BiometricManager.Authenticators.DEVICE_CREDENTIAL
        );
        JSObject ret = new JSObject();
        ret.put("available", canAuth == BiometricManager.BIOMETRIC_SUCCESS);
        ret.put("statusCode", canAuth);
        call.resolve(ret);
    }

    @PluginMethod
    public void authenticateBiometric(PluginCall call) {
        Activity activity = getActivity();
        if (activity == null) {
            call.reject("Activity unavailable");
            return;
        }
        String title = call.getString("title", "Unlock Rupees Finance");
        String subtitle = call.getString("subtitle", "Verify identity to continue");

        activity.runOnUiThread(() -> {
            Executor executor = ContextCompat.getMainExecutor(getContext());
            BiometricPrompt prompt = new BiometricPrompt(
                getActivity(),
                executor,
                new BiometricPrompt.AuthenticationCallback() {
                    @Override
                    public void onAuthenticationSucceeded(@NonNull BiometricPrompt.AuthenticationResult result) {
                        JSObject ret = new JSObject();
                        ret.put("authenticated", true);
                        call.resolve(ret);
                    }

                    @Override
                    public void onAuthenticationError(int errorCode, @NonNull CharSequence errString) {
                        call.reject(errString.toString(), String.valueOf(errorCode));
                    }

                    @Override
                    public void onAuthenticationFailed() {
                        // Prompt remains visible for retries
                    }
                }
            );

            BiometricPrompt.PromptInfo info = new BiometricPrompt.PromptInfo.Builder()
                .setTitle(title)
                .setSubtitle(subtitle)
                .setAllowedAuthenticators(
                    BiometricManager.Authenticators.BIOMETRIC_STRONG
                        | BiometricManager.Authenticators.DEVICE_CREDENTIAL
                )
                .build();
            prompt.authenticate(info);
        });
    }

    @PluginMethod
    public void purchaseSubscription(PluginCall call) {
        String productId = call.getString("productId", "");
        if (productId == null || productId.trim().isEmpty()) {
            call.reject("productId is required");
            return;
        }
        if (activePurchaseCall != null) {
            call.reject("Another purchase flow is already active");
            return;
        }
        activePurchaseCall = call;

        BillingClient client = ensureBillingClient();
        if (client.isReady()) {
            queryAndLaunchBilling(client, productId.trim());
        } else {
            client.startConnection(new BillingClientStateListener() {
                @Override
                public void onBillingSetupFinished(@NonNull BillingResult billingResult) {
                    if (billingResult.getResponseCode() == BillingClient.BillingResponseCode.OK) {
                        queryAndLaunchBilling(client, productId.trim());
                    } else {
                        finishPurchaseWithError("Google Play Billing unavailable: " + billingResult.getDebugMessage());
                    }
                }

                @Override
                public void onBillingServiceDisconnected() {
                    // Handled cleanly on next call
                }
            });
        }
    }

    private void queryAndLaunchBilling(BillingClient client, String productId) {
        QueryProductDetailsParams.Product product = QueryProductDetailsParams.Product.newBuilder()
            .setProductId(productId)
            .setProductType(BillingClient.ProductType.SUBS)
            .build();
        QueryProductDetailsParams params = QueryProductDetailsParams.newBuilder()
            .setProductList(Collections.singletonList(product))
            .build();

        client.queryProductDetailsAsync(params, (billingResult, queryProductDetailsResult) -> {
            if (billingResult.getResponseCode() != BillingClient.BillingResponseCode.OK) {
                finishPurchaseWithError("Unable to load Google Play subscription details.");
                return;
            }
            List<ProductDetails> detailsList = queryProductDetailsResult.getProductDetailsList();
            if (detailsList == null || detailsList.isEmpty()) {
                finishPurchaseWithError("Subscription product not configured in Play Console (" + productId + ").");
                return;
            }
            ProductDetails details = detailsList.get(0);
            List<ProductDetails.SubscriptionOfferDetails> offers = details.getSubscriptionOfferDetails();
            if (offers == null || offers.isEmpty()) {
                finishPurchaseWithError("No active base offer found for " + productId);
                return;
            }

            String offerToken = offers.get(0).getOfferToken();
            BillingFlowParams.ProductDetailsParams pdParams = BillingFlowParams.ProductDetailsParams.newBuilder()
                .setProductDetails(details)
                .setOfferToken(offerToken)
                .build();
            BillingFlowParams flowParams = BillingFlowParams.newBuilder()
                .setProductDetailsParamsList(Collections.singletonList(pdParams))
                .build();

            Activity activity = getActivity();
            if (activity == null) {
                finishPurchaseWithError("Activity unavailable for Play Billing");
                return;
            }
            activity.runOnUiThread(() -> {
                BillingResult launchResult = client.launchBillingFlow(activity, flowParams);
                if (launchResult.getResponseCode() != BillingClient.BillingResponseCode.OK) {
                    finishPurchaseWithError("Unable to open Google Play checkout: " + launchResult.getDebugMessage());
                }
            });
        });
    }

    @Override
    public void onPurchasesUpdated(@NonNull BillingResult billingResult, List<Purchase> purchases) {
        if (activePurchaseCall == null) return;
        int code = billingResult.getResponseCode();
        if (code == BillingClient.BillingResponseCode.OK && purchases != null && !purchases.isEmpty()) {
            Purchase latest = purchases.get(0);
            JSObject ret = new JSObject();
            ret.put("productId", latest.getProducts().isEmpty() ? "" : latest.getProducts().get(0));
            ret.put("purchaseToken", latest.getPurchaseToken());
            ret.put("orderId", latest.getOrderId() != null ? latest.getOrderId() : "");
            ret.put("purchaseState", latest.getPurchaseState());
            PluginCall call = activePurchaseCall;
            activePurchaseCall = null;
            call.resolve(ret);
        } else if (code == BillingClient.BillingResponseCode.USER_CANCELED) {
            finishPurchaseWithError("Purchase cancelled by user.");
        } else {
            finishPurchaseWithError("Google Play purchase failed: " + billingResult.getDebugMessage());
        }
    }

    private void finishPurchaseWithError(String message) {
        if (activePurchaseCall != null) {
            PluginCall call = activePurchaseCall;
            activePurchaseCall = null;
            call.reject(message);
        }
    }

    @PluginMethod
    public void restorePurchases(PluginCall call) {
        BillingClient client = ensureBillingClient();
        Runnable queryFn = () -> client.queryPurchasesAsync(
            QueryPurchasesParams.newBuilder().setProductType(BillingClient.ProductType.SUBS).build(),
            (billingResult, list) -> {
                if (billingResult.getResponseCode() != BillingClient.BillingResponseCode.OK) {
                    call.reject("Unable to query Google Play purchases");
                    return;
                }
                JSArray arr = new JSArray();
                for (Purchase p : list) {
                    if (p.getPurchaseState() == Purchase.PurchaseState.PURCHASED) {
                        JSObject item = new JSObject();
                        item.put("productId", p.getProducts().isEmpty() ? "" : p.getProducts().get(0));
                        item.put("purchaseToken", p.getPurchaseToken());
                        item.put("orderId", p.getOrderId() != null ? p.getOrderId() : "");
                        arr.put(item);
                    }
                }
                JSObject ret = new JSObject();
                ret.put("purchases", arr);
                call.resolve(ret);
            }
        );

        if (client.isReady()) {
            queryFn.run();
        } else {
            client.startConnection(new BillingClientStateListener() {
                @Override
                public void onBillingSetupFinished(@NonNull BillingResult billingResult) {
                    if (billingResult.getResponseCode() == BillingClient.BillingResponseCode.OK) {
                        queryFn.run();
                    } else {
                        call.reject("Google Play Billing unavailable");
                    }
                }

                @Override
                public void onBillingServiceDisconnected() {}
            });
        }
    }

    @PluginMethod
    public void shareText(PluginCall call) {
        String title = call.getString("title", "Rupees Finance Summary");
        String text = call.getString("text", "");
        Intent sendIntent = new Intent(Intent.ACTION_SEND);
        sendIntent.putExtra(Intent.EXTRA_SUBJECT, title);
        sendIntent.putExtra(Intent.EXTRA_TEXT, text);
        sendIntent.setType("text/plain");
        Intent chooser = Intent.createChooser(sendIntent, title);
        Activity activity = getActivity();
        if (activity != null) {
            activity.runOnUiThread(() -> activity.startActivity(chooser));
            call.resolve();
        } else {
            call.reject("Activity unavailable");
        }
    }
}
