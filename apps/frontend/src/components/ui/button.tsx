import Link from "next/link";
import type { ComponentProps } from "react";

type Variant = "primary" | "secondary" | "quiet" | "danger";
type Size = "md" | "sm" | "icon";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-dye text-on-dye hover:bg-dye-hover",
  secondary: "border border-line-strong bg-panel text-ink hover:bg-sunken",
  quiet: "text-ink hover:bg-ink/8",
  danger: "border border-bad text-bad bg-panel hover:bg-bad-soft",
};
const SIZES: Record<Size, string> = {
  md: "h-10 px-4 gap-2",
  sm: "h-8 px-3 gap-1.5 text-sm",
  icon: "size-9 justify-center",
};

export function buttonClass(variant: Variant = "secondary", size: Size = "md", extra = ""): string {
  return `inline-flex shrink-0 items-center justify-center whitespace-nowrap rounded-md font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${VARIANTS[variant]} ${SIZES[size]} ${extra}`;
}

type ButtonProps = ComponentProps<"button"> & { variant?: Variant; size?: Size };

export function Button({ variant, size, className = "", type = "button", ...props }: ButtonProps) {
  return <button type={type} className={buttonClass(variant, size, className)} {...props} />;
}

type LinkProps = ComponentProps<typeof Link> & { variant?: Variant; size?: Size };

export function ButtonLink({ variant, size, className = "", ...props }: LinkProps) {
  return <Link className={buttonClass(variant, size, className)} {...props} />;
}
