/** Next leaves browser assets out of its standalone output; put them where server.js serves them. */
import { cpSync } from "node:fs";

cpSync(".next/static", ".next/standalone/.next/static", { recursive: true });
