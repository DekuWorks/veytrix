import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, errorDetail } from "../api/client";
import type { SessionStatus } from "../api/types";
import type { SsoCallback, SsoProvider } from "./callback";
import { authPost } from "./request";
import "./auth.css";

const UNREACHABLE = "Veytrix could not be reached. Check your connection, then try again.";
const PROVIDER_NAMES: Record<SsoProvider, string> = { google: "Google", apple: "Apple" };
type LoginOptions = { providers: SsoProvider[]; phone_available?: boolean };
type StepUp = { requires_authenticator: true };
type Mode = "password" | "authenticator" | "phone-code";

type LoginPageProps = {
  onSignedIn: () => void;
  callback?: SsoCallback | null;
};

export function LoginPage({ onSignedIn, callback = null }: LoginPageProps) {
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [code, setCode] = useState("");
  const [mode, setMode] = useState<Mode>("password");
  const [busy, setBusy] = useState(Boolean(callback?.code));
  const [problem, setProblem] = useState<string | null>(null);
  const [options, setOptions] = useState<LoginOptions>({ providers: [] });
  const [optionsUnavailable, setOptionsUnavailable] = useState(false);
  const callbackRequest = useRef<Promise<StepUp> | null>(null);
  const codeInput = useRef<HTMLInputElement>(null);
  const passwordInput = useRef<HTMLInputElement>(null);
  const focusAfterRequest = useRef<"password" | "code" | null>(null);

  useEffect(() => {
    document.title = "Sign in · Veytrix";
    let active = true;
    authPost<LoginOptions>("/api/v1/auth/login", { intent: "options" })
      .then((value) => { if (active) setOptions(value); })
      .catch(() => { if (active) setOptionsUnavailable(true); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!callback) return;
    if (!callback.code || !callback.state) {
      setProblem("Sign-in was cancelled or the return link was incomplete. Start again.");
      focusAfterRequest.current = "password";
      setBusy(false);
      return;
    }
    // Strict Mode may run effects twice; the one-use callback is exchanged once.
    callbackRequest.current ??= authPost<StepUp>("/api/v1/auth/login", {
      intent: "sso_callback", provider: callback.provider, code: callback.code, state: callback.state,
    });
    let active = true;
    callbackRequest.current.then((result) => {
      if (active) {
        if (result.requires_authenticator) setMode("authenticator");
        else {
          setProblem("That sign-in could not be completed. Start again.");
          focusAfterRequest.current = "password";
        }
        setBusy(false);
      }
    }).catch((error: unknown) => {
      if (active) {
        setProblem(error instanceof ApiError ? errorDetail(error.body) ?? UNREACHABLE : UNREACHABLE);
        focusAfterRequest.current = "password";
        setBusy(false);
      }
    });
    return () => { active = false; };
  }, [callback]);

  useEffect(() => {
    if (mode !== "password") {
      setPassword("");
      setShowPassword(false);
      codeInput.current?.focus();
    }
  }, [mode]);

  useEffect(() => {
    if (!busy && focusAfterRequest.current) {
      const input = focusAfterRequest.current === "password" ? passwordInput : codeInput;
      input.current?.focus();
      focusAfterRequest.current = null;
    }
  }, [busy, mode]);

  function showError(error: unknown) {
    const detail = error instanceof ApiError ? errorDetail(error.body) : null;
    setProblem(detail ?? UNREACHABLE);
    setCode("");
    focusAfterRequest.current = "code";
    if (error instanceof ApiError && typeof error.body === "object" && error.body !== null
      && "restart_sign_in" in error.body && error.body.restart_sign_in === true) {
      setMode("password");
      focusAfterRequest.current = "password";
    }
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setProblem(null);
    try {
      const payload = mode === "password" ? { password, code }
        : mode === "phone-code" ? { intent: "phone_verify", code } : { intent: "sso_totp", code };
      const status = await authPost<SessionStatus | StepUp>("/api/v1/auth/login", payload);
      if ("signed_in" in status && status.signed_in) {
        setPassword("");
        setCode("");
        onSignedIn();
        return;
      }
      if ("requires_authenticator" in status && status.requires_authenticator) {
        setCode("");
        setMode("authenticator");
      } else {
        setProblem(UNREACHABLE);
        focusAfterRequest.current = "code";
      }
    } catch (error) {
      showError(error);
    }
    setBusy(false);
  }

  async function startProvider(provider: SsoProvider) {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    setPassword("");
    setShowPassword(false);
    try {
      const result = await authPost<{ authorization_url: string }>("/api/v1/auth/login", {
        intent: "sso_start", provider,
      });
      const url = new URL(result.authorization_url);
      const expected = provider === "google" ? "accounts.google.com" : "appleid.apple.com";
      if (url.protocol !== "https:" || url.hostname !== expected) throw new Error("Invalid provider");
      window.location.assign(url.href);
    } catch (error) {
      showError(error);
      focusAfterRequest.current = "password";
      setBusy(false);
    }
  }

  async function startPhone() {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    setPassword("");
    setShowPassword(false);
    try {
      const result = await authPost<{ requires_phone_code: true }>(
        "/api/v1/auth/login", { intent: "phone_start" },
      );
      if (!result.requires_phone_code) throw new Error("Phone sign-in was not started.");
      setCode("");
      setMode("phone-code");
    } catch (error) {
      showError(error);
      focusAfterRequest.current = "password";
    }
    setBusy(false);
  }

  async function usePassword() {
    if (busy) return;
    setBusy(true);
    try {
      await authPost("/api/v1/auth/login", { intent: "sso_cancel" });
      setMode("password");
      focusAfterRequest.current = "password";
      setCode("");
      setProblem(null);
    } catch (error) {
      showError(error);
    }
    setBusy(false);
  }

  const ready = (mode !== "password" || password.length > 0) && code.length === 6;
  const isSms = mode === "phone-code";
  const help = isSms ? "Enter the six-digit text message sent to your saved phone."
    : "Open your authenticator app and enter the current six-digit Veytrix code.";
  const hasOptions = options.providers.length > 0 || options.phone_available;

  return (
    <main className="auth-page bg-obsidian text-ink">
      <section className="auth-card vx-card" aria-labelledby="sign-in-title">
        <header>
          <p className="vx-kicker">Veytrix</p>
          <h1 className="vx-title" id="sign-in-title">Sign in</h1>
          <p className="vx-copy">Your private research desk.</p>
        </header>
        {mode !== "password" ? (
          <p className="auth-step" role="status">
            {isSms ? "Check your text messages" : "One more step: your authenticator"}
          </p>
        ) : null}
        <form className="auth-form" onSubmit={onSubmit} aria-busy={busy}>
          {mode === "password" ? (
            <div className="auth-field-group">
              <label htmlFor="owner-password">Password</label>
              <div className="auth-password">
                <input
                  className="vx-field" id="owner-password" ref={passwordInput}
                  type={showPassword ? "text" : "password"}
                  name="password" autoComplete="current-password" required value={password}
                  disabled={busy} onChange={(event) => setPassword(event.target.value)}
                />
                <button className="auth-reveal" type="button" disabled={busy}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  aria-pressed={showPassword} onClick={() => setShowPassword(!showPassword)}>
                  {showPassword ? "Hide" : "Show"}
                </button>
              </div>
            </div>
          ) : null}
          <div className="auth-field-group">
            <label htmlFor="owner-code">{isSms ? "Text message code" : "Authenticator code"}</label>
            <input
              className="vx-field font-mono" id="owner-code" ref={codeInput} name="code"
              autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required
              maxLength={8} value={code} disabled={busy} aria-describedby="code-help"
              onChange={(event) => setCode(event.target.value.replace(/\D/g, "").slice(0, 6))}
            />
            <p className="auth-help" id="code-help">{help}</p>
          </div>
          {problem !== null ? <p className="vx-alert" role="alert">{problem}</p> : null}
          <button type="submit" className="vx-btn auth-submit" disabled={busy || !ready}>
            {busy ? "Please wait…" : isSms ? "Verify text message" : "Sign in"}
          </button>
          <span className="sr-only" role="status">{busy ? "Sign-in is in progress." : ""}</span>
        </form>
        {mode === "password" && hasOptions ? (
          <div className="auth-alternatives" aria-label="Other sign-in methods">
            <p className="auth-divider">Or continue with</p>
            {options.providers.map((provider) => (
              <button className="vx-btn auth-provider" type="button" key={provider} disabled={busy}
                onClick={() => void startProvider(provider)}>
                Continue with {PROVIDER_NAMES[provider]}
              </button>
            ))}
            {options.phone_available ? (
              <button className="vx-btn auth-provider" type="button" disabled={busy}
                onClick={() => void startPhone()}>Text a code to my phone</button>
            ) : null}
            <p className="auth-help">Your authenticator code is required with every sign-in method.</p>
          </div>
        ) : mode !== "password" ? (
          <button className="vx-btn auth-provider" type="button" disabled={busy}
            onClick={() => void usePassword()}>Use password instead</button>
        ) : null}
        {optionsUnavailable ? <p className="auth-help">
          Additional sign-in methods could not be loaded. You can still use your password.
        </p> : null}
        <p className="auth-footnote">Owner access only. Keep your password and authenticator private.</p>
      </section>
    </main>
  );
}
