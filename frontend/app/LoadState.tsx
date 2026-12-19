export function Loading({ what = "" }: { what?: string }) {
  return (
    <p className="loading-row" role="status">
      <span className="loading-dot" aria-hidden />
      Loading{what && ` ${what}`}…
    </p>
  );
}

export function ErrorNotice({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="error-notice" role="alert">
      <span>{message}</span>
      {onRetry && (
        <button type="button" className="ghost" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}
