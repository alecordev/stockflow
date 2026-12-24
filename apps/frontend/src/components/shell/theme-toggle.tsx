"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { useHydrated } from "@/lib/hooks";
import { Button } from "../ui/button";

const ORDER = ["system", "light", "dark"] as const;
const LOOK = {
  system: { Icon: Monitor, label: "System theme" },
  light: { Icon: Sun, label: "Light theme" },
  dark: { Icon: Moon, label: "Dark theme" },
};

export function ThemeToggle() {
  const { theme, setTheme } = useTheme();
  const hydrated = useHydrated();
  const current = hydrated ? (ORDER.find((name) => name === theme) ?? "system") : "system";
  const next = ORDER[(ORDER.indexOf(current) + 1) % ORDER.length]!;
  const { Icon, label } = LOOK[current];
  return (
    <Button
      variant="quiet"
      size="icon"
      title={`${label}. Switch to ${LOOK[next].label.toLowerCase()}`}
      aria-label={`${label}. Switch to ${LOOK[next].label.toLowerCase()}`}
      onClick={() => setTheme(next)}
    >
      <Icon aria-hidden className="size-[18px]" />
    </Button>
  );
}
