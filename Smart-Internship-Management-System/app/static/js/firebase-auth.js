import { initializeApp } from "https://www.gstatic.com/firebasejs/10.12.2/firebase-app.js";
import {
    createUserWithEmailAndPassword,
    getAuth,
    GoogleAuthProvider,
    sendPasswordResetEmail,
    signInWithEmailAndPassword,
    signInWithPopup,
    updateProfile
} from "https://www.gstatic.com/firebasejs/10.12.2/firebase-auth.js";

let cachedAuth = null;

function showAuthAlert(message, type = "error") {
    const alertBox = document.getElementById("firebase-alert");
    if (!alertBox) {
        window.alert(message);
        return;
    }

    alertBox.textContent = message;
    alertBox.className = `alert ${type === "success" ? "success" : "error"}`;
    alertBox.hidden = false;
}

function clearAuthAlert() {
    const alertBox = document.getElementById("firebase-alert");
    if (alertBox) {
        alertBox.hidden = true;
        alertBox.textContent = "";
    }
}

function friendlyFirebaseError(error, fallbackMessage) {
    const code = error?.code || "";
    const map = {
        "auth/unauthorized-domain": "This domain is not authorized in Firebase Authentication.",
        "auth/popup-closed-by-user": "Google sign-in was cancelled.",
        "auth/popup-blocked": "Your browser blocked the sign-in popup. Allow popups and try again.",
        "auth/invalid-email": "Please enter a valid email address.",
        "auth/user-not-found": "No Firebase account found with that email.",
        "auth/wrong-password": "Incorrect email or password.",
        "auth/invalid-credential": "Invalid email or password.",
        "auth/email-already-in-use": "An account with this email already exists in Firebase.",
        "auth/weak-password": "Password should be at least 6 characters.",
        "auth/operation-not-allowed": "This sign-in method is not enabled in Firebase Console."
    };
    return map[code] || error?.message || fallbackMessage;
}

async function getFirebaseAuthInstance() {
    if (cachedAuth) {
        return cachedAuth;
    }

    const configResponse = await fetch("/firebase-config");
    const configData = await configResponse.json().catch(() => ({}));

    if (!configResponse.ok || !configData.apiKey) {
        throw new Error(
            configData.detail || "Firebase authentication is not configured yet."
        );
    }

    const firebaseApp = initializeApp(configData);
    cachedAuth = getAuth(firebaseApp);
    return cachedAuth;
}

async function exchangeFirebaseToken(user, extraFields = {}) {
    const idToken = await user.getIdToken();
    const roleField = document.getElementById("role");
    const companyField = document.getElementById("company_name");
    const fullNameField = document.getElementById("full_name");

    const response = await fetch("/auth/firebase", {
        method: "POST",
        headers: {
            "Content-Type": "application/json"
        },
        body: JSON.stringify({
            id_token: idToken,
            role: roleField ? roleField.value : "",
            company_name: companyField ? companyField.value.trim() : "",
            full_name: fullNameField ? fullNameField.value.trim() : "",
            ...extraFields
        })
    });

    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new Error(data.detail || "Firebase authentication failed.");
    }

    window.location.assign(data.redirect_url);
}

function setBusy(element, busy) {
    if (!element) return;
    element.disabled = busy;
    element.style.pointerEvents = busy ? "none" : "";
    element.style.opacity = busy ? "0.6" : "";
}

const googleButton = document.getElementById("google-signin");
if (googleButton) {
    googleButton.addEventListener("click", async (event) => {
        event.preventDefault();
        clearAuthAlert();
        setBusy(googleButton, true);

        try {
            const auth = await getFirebaseAuthInstance();
            const provider = new GoogleAuthProvider();
            provider.setCustomParameters({ prompt: "select_account" });

            const result = await signInWithPopup(auth, provider);
            await exchangeFirebaseToken(result.user);
        } catch (error) {
            console.error("Google sign-in error:", error);
            showAuthAlert(friendlyFirebaseError(error, "Unable to sign in with Google."));
        } finally {
            setBusy(googleButton, false);
        }
    });
}

const firebaseEmailSignInBtn = document.getElementById("firebase-email-signin");
if (firebaseEmailSignInBtn) {
    firebaseEmailSignInBtn.addEventListener("click", async () => {
        clearAuthAlert();
        const email = document.getElementById("email")?.value.trim() || "";
        const password = document.getElementById("password")?.value || "";

        if (!email || !password) {
            showAuthAlert("Please enter your email and password first.");
            return;
        }

        setBusy(firebaseEmailSignInBtn, true);
        try {
            const auth = await getFirebaseAuthInstance();
            const result = await signInWithEmailAndPassword(auth, email, password);
            await exchangeFirebaseToken(result.user);
        } catch (error) {
            console.error("Firebase email sign-in error:", error);
            showAuthAlert(friendlyFirebaseError(error, "Unable to sign in with Firebase."));
        } finally {
            setBusy(firebaseEmailSignInBtn, false);
        }
    });
}

const firebaseEmailSignUpBtn = document.getElementById("firebase-email-signup");
if (firebaseEmailSignUpBtn) {
    firebaseEmailSignUpBtn.addEventListener("click", async () => {
        clearAuthAlert();
        const fullName = document.getElementById("full_name")?.value.trim() || "";
        const email = document.getElementById("email")?.value.trim() || "";
        const password = document.getElementById("password")?.value || "";
        const role = document.getElementById("role")?.value || "";
        const companyName = document.getElementById("company_name")?.value.trim() || "";

        if (!fullName || !email || !role || password.length < 8) {
            showAuthAlert("Enter full name, email, account type, and an 8+ character password.");
            return;
        }
        if (role === "company" && !companyName) {
            showAuthAlert("Please enter your company name.");
            return;
        }

        setBusy(firebaseEmailSignUpBtn, true);
        try {
            const auth = await getFirebaseAuthInstance();
            const result = await createUserWithEmailAndPassword(auth, email, password);
            await updateProfile(result.user, { displayName: fullName });
            await exchangeFirebaseToken(result.user, {
                role,
                company_name: companyName,
                full_name: fullName
            });
        } catch (error) {
            console.error("Firebase email registration error:", error);
            showAuthAlert(friendlyFirebaseError(error, "Unable to register with Firebase."));
        } finally {
            setBusy(firebaseEmailSignUpBtn, false);
        }
    });
}

const forgotPasswordBtn = document.getElementById("firebase-forgot-password");
if (forgotPasswordBtn) {
    forgotPasswordBtn.addEventListener("click", async (event) => {
        event.preventDefault();
        clearAuthAlert();
        const email = document.getElementById("email")?.value.trim() || "";
        if (!email) {
            showAuthAlert("Enter your email address above to receive a password reset link.");
            return;
        }

        setBusy(forgotPasswordBtn, true);
        try {
            const auth = await getFirebaseAuthInstance();
            await sendPasswordResetEmail(auth, email);
            showAuthAlert(`Password reset email sent to ${email}.`, "success");
        } catch (error) {
            console.error("Firebase password reset error:", error);
            showAuthAlert(friendlyFirebaseError(error, "Unable to send password reset email."));
        } finally {
            setBusy(forgotPasswordBtn, false);
        }
    });
}
