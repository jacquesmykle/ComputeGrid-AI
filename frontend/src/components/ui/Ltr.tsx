import React from "react";

interface LtrProps extends React.HTMLAttributes<HTMLSpanElement> {
  mono?: boolean;
  tabular?: boolean;
  block?: boolean;
}

/**
 * Bidirectional isolation wrapper for technical IDs (WS-01), IPs, timestamps,
 * wattage (414W), percentages, and currency (₪0.62) inside Hebrew RTL prose.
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
  return (
    <span
      dir="ltr"
      className={`ltr-isolate ${isBlock ? "block" : "inline-block"} ${
        tabular ? "tabular" : ""
      } ${mono ? "font-mono" : ""} ${className}`.trim()}
      {...rest}
    >
      {children}
    </span>
  );
};
