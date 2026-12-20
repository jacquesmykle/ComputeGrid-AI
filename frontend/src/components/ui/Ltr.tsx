import React from "react";

interface LtrProps extends React.HTMLAttributes<HTMLElement> {
  mono?: boolean;
  tabular?: boolean;
  block?: boolean;
}

/**
 * Bidirectional isolation wrapper using semantic <bdi dir="ltr"> (or block <span>)
 * for Latin IDs (WS-01), units (273 W), timestamps (15:11:18), throughput, and currency.
 */
export const Ltr: React.FC<LtrProps> = ({
  mono = false,
  tabular = true,
  block = false,
  className = "",
  children,
  ...rest
}) => {
  const isBlock = block || /\bblock\b/.test(className);
  const cls = `ltr-isolate ${tabular ? "tabular" : ""} ${mono ? "font-mono" : ""} ${className}`.trim();

  if (isBlock) {
    return (
      <span dir="ltr" className={`block ${cls}`} {...rest}>
        {children}
      </span>
    );
  }

  return (
    <bdi dir="ltr" className={cls} {...rest}>
      {children}
    </bdi>
  );
};
