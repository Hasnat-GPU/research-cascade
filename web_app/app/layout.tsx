import type { CSSProperties, ReactNode } from "react";
import tokens from "../../contracts/design_tokens.json";
import "./globals.css";
const vars: Record<string, string> = {};
for (const [group, values] of Object.entries(tokens)) {
  if (typeof values !== "object") continue;
  for (const [name, value] of Object.entries(values)) {
    if (typeof value === "number")
      vars["--" + group + "-" + name] =
        value + (group === "motion" ? "ms" : "px");
    else if (typeof value === "string") vars["--" + group + "-" + name] = value;
  }
}
export const metadata = { title: "Research Cascade" };
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" style={vars as CSSProperties}>
      <body>{children}</body>
    </html>
  );
}
