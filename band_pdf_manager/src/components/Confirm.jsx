import { useState } from "react";

// A button that asks before it acts: pressing `label` shows `question` with one button per choice, and Cancel.
// choices: [{ label, onChoose, danger }]
const Confirm = ({ label, ariaLabel, question, choices, disabled }) => {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <button type="button" className="small" aria-label={ariaLabel} disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </button>
    );
  }
  return (
    <div className="confirm" role="group" aria-label={ariaLabel ?? label}>
      <p>{question}</p>
      {choices.map((choice) => (
        <button key={choice.label} type="button" className={choice.danger ? "danger" : undefined} disabled={disabled}
                onClick={() => { setAsking(false); choice.onChoose(); }}>
          {choice.label}
        </button>
      ))}
      <button type="button" onClick={() => setAsking(false)}>Cancel</button>
    </div>
  );
};

export default Confirm;
