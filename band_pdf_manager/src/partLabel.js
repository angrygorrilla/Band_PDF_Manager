// "Humoreske - Clarinet.pdf" listed under the score "Humoreske" -> "Clarinet"
export const partLabel = (name, title) => {
  const base = name.replace(/\.pdf$/i, "");
  return base.startsWith(`${title} - `) ? base.slice(title.length + 3) : base;
};
