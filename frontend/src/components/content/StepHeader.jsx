// "Step N of 3" above the page title (M2-2, M2-3).
export default function StepHeader({ step, title, children }) {
  return (
    <div className="page-heading step-header">
      <p className="step-label">Step {step} of 3</p>
      <h1>{title}</h1>
      {children && <p className="muted">{children}</p>}
    </div>
  );
}
