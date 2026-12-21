import React, { useEffect, useRef, useState } from "react";
import { Lock, LogIn, Moon, ShieldCheck, Sun } from "lucide-react";
import { Button } from "./ui/Button";
import { Ltr } from "./ui/Ltr";
import { topologyLabelHe } from "../utils/hebrewFormat";

interface LoginScreenProps {
  tone: "light" | "dark";
  onToggleTone: () => void;
  deploymentTopology: string;
  onLogin: (username: string, password: string) => Promise<{ ok: boolean; error?: string }>;
}

function LoginBrandMark() {
  return (
    <svg viewBox="0 0 32 32" className="h-[30px] w-[30px] text-[var(--ink)]" aria-hidden="true" fill="currentColor">
      <rect width="9" height="9" x="0" y="1" rx="2" />
      <rect width="9" height="9" x="11" y="1" rx="2" />
      <rect width="8" height="8" x="23.1" y="1" rx="1.6" transform="rotate(14 27 5)" opacity=".68" />
      <rect width="9" height="9" x="0" y="12" rx="2" />
      <rect width="9" height="9" x="0" y="23" rx="2" />
      <rect width="9" height="9" x="11" y="23" rx="2" />
      <rect width="9" height="9" x="22" y="23" rx="2" />
      <rect width="9" height="9" x="22" y="12" rx="2" />
    </svg>
  );
}

export const LoginScreen: React.FC<LoginScreenProps> = ({
  tone,
  onToggleTone,
  deploymentTopology,
  onLogin,
}) => {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const userRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    userRef.current?.focus();
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const u = username.trim();
    if (!u || !password) {
      setErrorMsg("יש להזין שם משתמש וסיסמה.");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await onLogin(u, password);
      if (!res.ok) {
        setErrorMsg(res.error || "שם משתמש או סיסמה שגויים.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg)] text-[var(--ink)]">
      <header className="cg-top">
        <div className="cg-wrap cg-nav">
          <div className="cg-brand">
            <LoginBrandMark />
            <span dir="ltr">ComputeGrid</span>
          </div>

          <div className="cg-act">
            <span className="text-[13px] text-[var(--muted)]">{topologyLabelHe(deploymentTopology)}</span>
            <button
              type="button"
              onClick={onToggleTone}
              className="cg-round"
              title={tone === "light" ? "מעבר למצב כהה" : "מעבר למצב בהיר"}
              aria-label={tone === "light" ? "מעבר למצב כהה" : "מעבר למצב בהיר"}
            >
              {tone === "light" ? (
                <Moon className="h-[17px] w-[17px]" aria-hidden="true" />
              ) : (
                <Sun className="h-[17px] w-[17px]" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-10">
        <section className="cg-panel w-full max-w-[430px] p-[28px]" aria-label="התחברות ללוח הבקרה">
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-[10px] bg-[var(--tint)] text-[var(--accent)]">
              <Lock className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <h1 className="text-[22px] font-semibold tracking-tight text-[var(--ink)]">התחברות למערכת</h1>
              <p className="text-[13px] text-[var(--muted)]">
                גישה מבוקרת לפי תפקיד (<Ltr>viewer</Ltr>, <Ltr>operator</Ltr>, <Ltr>admin</Ltr>)
              </p>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <label className="block text-[14px] font-medium text-[var(--ink)]">
              שם משתמש
              <input
                ref={userRef}
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value);
                  if (errorMsg) setErrorMsg(null);
                }}
                disabled={submitting}
                dir="ltr"
                placeholder="operator"
                className="cg-input mt-1.5 block w-full text-left"
              />
            </label>

            <label className="block text-[14px] font-medium text-[var(--ink)]">
              סיסמה
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (errorMsg) setErrorMsg(null);
                }}
                disabled={submitting}
                dir="ltr"
                placeholder="••••••••"
                className="cg-input mt-1.5 block w-full text-left"
              />
            </label>

            {errorMsg && (
              <div
                role="alert"
                className="rounded-[8px] border border-[var(--badline)] bg-[color-mix(in_srgb,var(--bad)_7%,var(--paper))] px-3.5 py-2.5 text-[14px] text-[var(--bad)]"
              >
                {errorMsg}
              </div>
            )}

            <div className="pt-2">
              <Button
                type="submit"
                variant="primary"
                loading={submitting}
                icon={<LogIn className="h-4 w-4" />}
                className="w-full justify-center"
              >
                כניסה ללוח הבקרה
              </Button>
            </div>
          </form>

          <div className="mt-6 flex items-start gap-2 border-t border-[var(--rule)] pt-4 text-[13px] leading-[1.55] text-[var(--soft)]">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[var(--good)]" aria-hidden="true" />
            <span>
              אימות מאובטח מופעל (<Ltr>AUTH_MODE=enforced</Ltr>). פעולות מדיניות ושחרור עצירת חירום נרשמות
              ביומן הביקורת ודורשות אימות מנהל מערכת.
            </span>
          </div>
        </section>
      </main>
    </div>
  );
};
