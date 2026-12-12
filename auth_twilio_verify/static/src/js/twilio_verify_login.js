/** @odoo-module **/
// Copyright 2026 Avunu LLC (avu.nu)
// License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)

import {_t} from "@web/core/l10n/translation";
import publicWidget from "@web/legacy/js/public/public_widget";

const PHONE_PATTERN = /^\+[0-9 ().-]{7,24}$/;
const CODE_PATTERN = /^[0-9]{6}$/;
const OTP_TIMEOUT_MS = 600 * 1000;
const RESEND_DELAY_MS = 30 * 1000;
const DEFAULT_TARGET = "/odoo";

/**
 * Only a same-site path is used for the final navigation. The server already
 * validates the redirect; this is a second check on the client.
 */
function isSafePath(value) {
    return (
        typeof value === "string" &&
        value.startsWith("/") &&
        !value.startsWith("//") &&
        !value.includes("\\")
    );
}

function isEnterKey(ev) {
    return (ev.originalEvent || ev).key === "Enter";
}

function toBase64Url(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (const byte of bytes) {
        binary += String.fromCharCode(byte);
    }
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/[=]+$/, "");
}

function fromBase64Url(value) {
    const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), "=");
    return Uint8Array.from(atob(padded), (char) => char.charCodeAt(0)).buffer;
}

/** The server's request options, with the binary fields the browser expects. */
function passkeyRequestOptions(options) {
    const publicKey = {...options, challenge: fromBase64Url(options.challenge)};
    if (Array.isArray(options.allowCredentials)) {
        publicKey.allowCredentials = options.allowCredentials.map((item) => ({
            ...item,
            id: fromBase64Url(item.id),
        }));
    }
    return publicKey;
}

/** The assertion as JSON with base64url fields, the shape the server verifies. */
function passkeyResponseJson(credential) {
    const response = credential.response;
    const json = {
        id: credential.id,
        rawId: toBase64Url(credential.rawId),
        type: credential.type,
        response: {
            authenticatorData: toBase64Url(response.authenticatorData),
            clientDataJSON: toBase64Url(response.clientDataJSON),
            signature: toBase64Url(response.signature),
        },
        clientExtensionResults: credential.getClientExtensionResults
            ? credential.getClientExtensionResults()
            : {},
    };
    if (response.userHandle) {
        json.response.userHandle = toBase64Url(response.userHandle);
    }
    if (credential.authenticatorAttachment) {
        json.authenticatorAttachment = credential.authenticatorAttachment;
    }
    return json;
}

publicWidget.registry.twilioVerifyLogin = publicWidget.Widget.extend({
    selector: "#o_twilio_verify",
    events: {
        "click #o_twilio_verify_start": "_onStartClick",
        "click #o_twilio_verify_send": "_onSendClick",
        "click #o_twilio_verify_submit": "_onSubmitClick",
        "click #o_twilio_verify_resend": "_onResendClick",
        "click #o_twilio_verify_back": "_onBackClick",
        "click #o_twilio_verify_passkey": "_onPasskeyClick",
        "click #o_twilio_verify_passkey_back": "_onBackClick",
        "keydown #o_twilio_verify_phone": "_onPhoneKeydown",
        "keydown #o_twilio_verify_code": "_onCodeKeydown",
    },

    init() {
        this._super(...arguments);
        // Number from the phone step, kept in memory for the check request.
        this._phone = "";
        // True while a request is in flight; guards every submission.
        this._busy = false;
        // Incremented on Back and on destroy so late responses are ignored.
        this._flow = 0;
        this._otpController = null;
        this._otpTimer = null;
        // A WebOTP code that arrives before the code step is shown.
        this._pendingOtp = null;
        this._resendTimer = null;
    },

    destroy() {
        this._flow += 1;
        this._abortOtp();
        window.clearTimeout(this._resendTimer);
        this._super(...arguments);
    },

    // --------------------------------------------------------------------------
    // Handlers
    // --------------------------------------------------------------------------

    _onStartClick() {
        this._show("o_twilio_verify_start", false);
        this._show("o_twilio_verify_phone_step", true);
        this._el("o_twilio_verify_phone").focus();
    },

    _onSendClick() {
        const phone = this._el("o_twilio_verify_phone").value.trim();
        if (!PHONE_PATTERN.test(phone)) {
            this._setMessage(
                _t("Enter your mobile number with the country code, starting with +.")
            );
            return;
        }
        this._requestCode(phone);
    },

    _onPhoneKeydown(ev) {
        if (isEnterKey(ev)) {
            ev.preventDefault();
            this._onSendClick();
        }
    },

    _onResendClick() {
        this._requestCode(this._phone);
    },

    _onSubmitClick() {
        this._checkCode();
    },

    _onCodeKeydown(ev) {
        if (isEnterKey(ev)) {
            ev.preventDefault();
            this._checkCode();
        }
    },

    _onPasskeyClick() {
        this._checkPasskey();
    },

    _onBackClick() {
        this._flow += 1;
        this._abortOtp();
        this._pendingOtp = null;
        this._stopResendCooldown();
        this._el("o_twilio_verify_code").value = "";
        this._setMessage("");
        this._show("o_twilio_verify_code_step", false);
        this._show("o_twilio_verify_passkey_step", false);
        this._show("o_twilio_verify_phone_step", true);
        this._el("o_twilio_verify_phone").focus();
    },

    // --------------------------------------------------------------------------
    // Request and check
    // --------------------------------------------------------------------------

    async _requestCode(phone) {
        if (this._busy) {
            return;
        }
        this._phone = phone;
        const flow = this._flow;
        // A resend from the code step: an earlier code may still be valid.
        const resending = !this._el("o_twilio_verify_code_step").classList.contains(
            "d-none"
        );
        this._busy = true;
        this._pendingOtp = null;
        this._setMessage("");
        // WebOTP must be armed before the request so the SMS can be read.
        this._armOtp();
        const result = await this._post(this.el.dataset.requestUrl, {phone});
        this._busy = false;
        if (flow !== this._flow) {
            return;
        }
        if (result.payload) {
            this._showCodeStep();
        } else {
            this._pendingOtp = null;
            if (resending) {
                // The refused send left the earlier code valid, so keep WebOTP armed.
                this._armOtp();
            } else {
                this._abortOtp();
            }
            this._setMessage(result.error);
        }
    },

    async _checkCode() {
        if (this._busy) {
            return;
        }
        const code = this._el("o_twilio_verify_code").value.trim();
        if (!CODE_PATTERN.test(code)) {
            this._setMessage(
                _t("Enter the code from the text message. It has 6 digits.")
            );
            return;
        }
        const flow = this._flow;
        this._busy = true;
        this._setMessage("");
        const result = await this._post(this.el.dataset.checkUrl, {
            phone: this._phone,
            code,
            redirect: this._redirectValue(),
        });
        if (result.payload) {
            this._abortOtp();
            if (result.payload.status === "passkey") {
                // The code is accepted and the server waits for the passkey. After
                // Back, the phone step is showing, so the passkey step must not open.
                if (flow !== this._flow) {
                    this._busy = false;
                    return;
                }
                // The passkey is the step after the code.
                this._showPasskeyStep();
                return;
            }
            // The server has signed the session in; leave the page.
            this._navigate(result.payload.redirect);
            return;
        }
        this._busy = false;
        if (flow === this._flow) {
            this._setMessage(result.error);
        }
    },

    async _checkPasskey() {
        if (this._busy) {
            return;
        }
        if (!window.PublicKeyCredential || !navigator.credentials) {
            this._setMessage(_t("Passkeys are not available in this browser."));
            return;
        }
        this._busy = true;
        this._setMessage("");
        const flow = this._flow;
        const started = await this._send(this.el.dataset.passkeyStartUrl, {});
        if (flow !== this._flow) {
            this._busy = false;
            return;
        }
        if (!started.ok || !started.payload || !started.payload.challenge) {
            this._busy = false;
            this._showPasskeyError(
                started.payload && started.payload.error,
                this._errorText(started.payload)
            );
            return;
        }
        const assertion = await this._passkeyAssertion(started.payload);
        if (flow !== this._flow) {
            this._busy = false;
            return;
        }
        if (assertion.error) {
            this._busy = false;
            this._setMessage(assertion.error);
            return;
        }
        const result = await this._post(this.el.dataset.passkeyCheckUrl, {
            webauthn_response: assertion.json,
            redirect: this._redirectValue(),
        });
        if (result.payload) {
            this._navigate(result.payload.redirect);
            return;
        }
        this._busy = false;
        if (flow === this._flow) {
            this._showPasskeyError(result.errorCode, result.error);
        }
    },

    // --------------------------------------------------------------------------
    // WebOTP
    // --------------------------------------------------------------------------

    _armOtp() {
        this._abortOtp();
        if (!window.isSecureContext || !("OTPCredential" in window)) {
            return;
        }
        const controller = new AbortController();
        this._otpController = controller;
        this._otpTimer = window.setTimeout(() => this._abortOtp(), OTP_TIMEOUT_MS);
        navigator.credentials
            .get({otp: {transport: ["sms"]}, signal: controller.signal})
            .then((credential) => this._onOtpCredential(controller, credential))
            .catch(() => null);
    },

    _onOtpCredential(controller, credential) {
        if (controller !== this._otpController || !credential || !credential.code) {
            return;
        }
        this._abortOtp();
        const code = String(credential.code);
        if (this._el("o_twilio_verify_code_step").classList.contains("d-none")) {
            // Keep the code. _showCodeStep applies it once the step is shown.
            this._pendingOtp = code;
            return;
        }
        this._el("o_twilio_verify_code").value = code;
        this._checkCode();
    },

    _abortOtp() {
        window.clearTimeout(this._otpTimer);
        this._otpTimer = null;
        if (this._otpController) {
            this._otpController.abort();
            this._otpController = null;
        }
    },

    // --------------------------------------------------------------------------
    // Steps and resend cooldown
    // --------------------------------------------------------------------------

    _showCodeStep() {
        this._show("o_twilio_verify_phone_step", false);
        this._show("o_twilio_verify_code_step", true);
        this._el("o_twilio_verify_code").value = "";
        this._setMessage(
            _t(
                "If this number can be used to sign in, we have sent a code by text message. Enter the code below."
            )
        );
        this._startResendCooldown();
        this._el("o_twilio_verify_code").focus();
        const pending = this._pendingOtp;
        this._pendingOtp = null;
        if (pending) {
            this._el("o_twilio_verify_code").value = pending;
            this._checkCode();
        }
    },

    _showPasskeyStep() {
        this._busy = false;
        this._stopResendCooldown();
        this._show("o_twilio_verify_code_step", false);
        this._show("o_twilio_verify_passkey_step", true);
        this._setMessage(_t("Confirm with your passkey to finish signing in."));
        this._el("o_twilio_verify_passkey").focus();
    },

    _startResendCooldown() {
        this._stopResendCooldown();
        this._el("o_twilio_verify_resend").disabled = true;
        this._resendTimer = window.setTimeout(
            () => this._stopResendCooldown(),
            RESEND_DELAY_MS
        );
    },

    _stopResendCooldown() {
        window.clearTimeout(this._resendTimer);
        this._resendTimer = null;
        this._el("o_twilio_verify_resend").disabled = false;
    },

    // --------------------------------------------------------------------------
    // Network helpers
    // --------------------------------------------------------------------------

    async _send(url, fields) {
        try {
            const response = await fetch(url, {
                method: "POST",
                body: this._formData(fields),
                credentials: "same-origin",
            });
            // A framework or proxy error page is not JSON; treat it as unavailable.
            const payload = await response.json().catch(() => null);
            return {ok: response.ok, payload};
        } catch {
            return {ok: false, payload: null};
        }
    },

    async _post(url, fields) {
        const {ok, payload} = await this._send(url, fields);
        if (
            ok &&
            payload &&
            (payload.status === "ok" || payload.status === "passkey")
        ) {
            return {payload};
        }
        return {
            error: this._errorText(payload),
            errorCode: payload ? payload.error : undefined,
        };
    },

    /**
     * Ask the browser for the passkey. Resolves to {json} or to {error} with the
     * message to show. Each failure has its own message: a challenge that cannot be
     * converted is a fault in the response, not a passkey the user cancelled.
     */
    async _passkeyAssertion(options) {
        let publicKey = null;
        try {
            publicKey = passkeyRequestOptions(options);
        } catch {
            return {error: _t("Passkey sign-in could not start. Try again.")};
        }
        let credential = null;
        try {
            credential = await navigator.credentials.get({publicKey});
        } catch {
            credential = null;
        }
        if (!credential) {
            return {error: _t("The passkey was not confirmed. Try again.")};
        }
        try {
            return {json: JSON.stringify(passkeyResponseJson(credential))};
        } catch {
            return {error: _t("The passkey response could not be read. Try again.")};
        }
    },

    /**
     * Show a passkey failure. An expired sign-in cannot be retried on the server,
     * so it returns to the phone step to request a new code.
     */
    _showPasskeyError(code, message) {
        this._busy = false;
        if (code === "passkey_expired") {
            this._onBackClick();
        }
        this._setMessage(message);
    },

    _errorText(payload) {
        if (payload && typeof payload.message === "string" && payload.message) {
            return payload.message;
        }
        return _t("Text-message sign-in is not available. Sign in with your password.");
    },

    _formData(fields) {
        const data = new FormData();
        data.append("csrf_token", this._el("o_twilio_verify_csrf").value);
        for (const [name, value] of Object.entries(fields)) {
            data.append(name, value);
        }
        return data;
    },

    _redirectValue() {
        const input = document.querySelector(
            "form.oe_login_form input[name='redirect']"
        );
        return input ? input.value : "";
    },

    _navigate(target) {
        window.location.assign(isSafePath(target) ? target : DEFAULT_TARGET);
    },

    // --------------------------------------------------------------------------
    // DOM helpers
    // --------------------------------------------------------------------------

    _el(id) {
        return this.el.querySelector(`#${id}`);
    },

    _show(id, visible) {
        this._el(id).classList.toggle("d-none", !visible);
    },

    _setMessage(text) {
        this._el("o_twilio_verify_message").textContent = text;
    },
});
