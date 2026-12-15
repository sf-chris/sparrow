plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// One number, kept in android-tv/VERSION: the server reads the same file to
// tell a TV there's a newer app.
val sparrowVersion = rootProject.file("VERSION").readText().trim().toInt()

android {
    namespace = "com.streamsparrow.tv"
    compileSdk = 35
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "com.streamsparrow.tv"
        minSdk = 24
        // 33 on purpose: the listening service needs no foreground-service type.
        targetSdk = 33
        versionCode = sparrowVersion
        versionName = "1.$sparrowVersion"
    }

    buildTypes {
        release {
            // Unsigned: each Sparrow server signs the app with its own key.
            isMinifyEnabled = true
            isShrinkResources = true
            vcsInfo.include = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        buildConfig = true
    }
    // Nothing of Google's in the signing block the server writes.
    dependenciesInfo {
        includeInApk = false
        includeInBundle = false
    }
    lint {
        checkReleaseBuilds = false
    }
}

dependencies {
    val media3 = "1.9.4"
    implementation("androidx.media3:media3-exoplayer:$media3")
    implementation("androidx.media3:media3-exoplayer-hls:$media3")
    implementation("androidx.media3:media3-ui:$media3")
    implementation("com.google.zxing:core:3.5.3")
}
