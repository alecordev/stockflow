import type { ValidationIssue } from "@/lib/api";

export function IssueList({
  issues,
  onSelect,
}: {
  issues: readonly ValidationIssue[];
  onSelect?: (issue: ValidationIssue) => void;
}) {
  return (
    <ul className="flex flex-col gap-1">
      {issues.map((issue, index) => {
        const body = (
          <>
            {issue.path && <code className="mr-2 font-mono text-[0.8125rem]">{issue.path}</code>}
            {issue.message}
          </>
        );
        return (
          <li key={`${issue.path}:${index}`} className="wrap-anywhere">
            {onSelect ? (
              <button type="button" className="text-left underline-offset-4 hover:underline" onClick={() => onSelect(issue)}>
                {body}
              </button>
            ) : (
              body
            )}
          </li>
        );
      })}
    </ul>
  );
}
