// A page that only says something: loading, not found, could not be reached.

export function Notice({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <main className="notice">
      <h1>{title}</h1>
      {children ? <p>{children}</p> : null}
    </main>
  );
}
