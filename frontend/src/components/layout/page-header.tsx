export function PageHeader({ title, description }: { title: string; description?: string }) {
  return (
    <div className="mb-6">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
    </div>
  );
}

export function ComingSoon({ title, phase, what }: { title: string; phase: number; what: string }) {
  return (
    <>
      <PageHeader title={title} />
      <div className="rounded-xl border border-dashed p-10 text-center">
        <p className="text-sm font-medium">Arrives in Phase {phase}</p>
        <p className="mt-1 text-sm text-muted-foreground">{what}</p>
      </div>
    </>
  );
}
