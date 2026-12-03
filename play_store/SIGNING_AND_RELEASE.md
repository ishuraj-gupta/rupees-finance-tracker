# Android Release Signing & Internal Testing Guide

## 1. Generate Private Release Upload Keystore (Run Once Locally, Never Commit)
```powershell
keytool -genkey -v -keystore C:\Users\ISHURAJ\rupees-release.keystore -alias rupeesfinance -keyalg RSA -keysize 2048 -validity 10000
```

## 2. Create `android/keystore.properties` (Gitignored)
```properties
storeFile=C:\\Users\\ISHURAJ\\rupees-release.keystore
storePassword=<YOUR_STORE_PASSWORD>
keyAlias=rupeesfinance
keyPassword=<YOUR_KEY_PASSWORD>
```

## 3. Configure Android App Links (`/.well-known/assetlinks.json`)
Extract your Play App Signing SHA-256 certificate fingerprint from Play Console (`Setup -> App integrity`) and set `ANDROID_APP_LINKS_SHA256` on Render so `https://rupees-finance-tracker.onrender.com/.well-known/assetlinks.json` authorizes `com.istaron.rupeesfinance`.

## 4. Build Debug APK & Release AAB
```powershell
cd android
.\gradlew.bat assembleDebug
.\gradlew.bat bundleRelease
```
- Debug APK: `android/app/build/outputs/apk/debug/app-debug.apk`
- Signed/Release AAB: `android/app/build/outputs/bundle/release/app-release.aab`
