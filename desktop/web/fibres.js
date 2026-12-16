// Paper study: both bands and their registration marks share the same geometry.
// Each caller owns the instance. Only the opening layer animates its copy.
export function engraving() {
  const band = (n, shape) => Array.from({length:n}, (_,i) => '<path pathLength="1" d="'+shape(i/(n-1))+'"/>').join('');
  const top = band(26, t => {
    const theta = Math.sin(t * Math.PI);
    return `M 25 153 C ${125-91*t} ${114-135*t} ${209+99*t} ${247-273*t} 261 54 C ${278+43*theta} ${19-11*t} ${241-85*t} ${-31+92*t} 155 122`;
  });
  const bottom = band(26, t => {
    const theta = Math.sin(t * Math.PI);
    return `M 294 80 C ${198+85*t} ${116+115*t} ${91-55*t} ${3+225*t} 59 188 C ${21-18*theta} ${238+50*t} ${106+80*t} ${250-132*t} 155 122`;
  });
  const host = document.createElement('template');
  host.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" class="engraving" aria-hidden="true" viewBox="0 0 320 248" fill="none" stroke="none">
    <g stroke="var(--etch-guide)" stroke-width=".75">
      <circle cx="155" cy="122" r="106" stroke-dasharray="1 4"/>
      <path d="M 13 221 L 288 32 M 25 153 L 294 80" />
      <path d="M155 0 V 244 M 9 122 H304" stroke-dasharray="2 5"/>
    </g>
    <g class="filaments" stroke="var(--etch-ink)" stroke-width=".68">${top}</g>
    <g class="filaments" stroke="var(--etch-red)" stroke-width=".65">${bottom}</g>
    <g fill="var(--etch-ink-dot)"><circle cx="25" cy="153" r="3.5"/><circle cx="261" cy="54" r="4"/><circle cx="155" cy="16" r="2.5"/></g>
    <g fill="var(--etch-node)"><circle class="junction" cx="155" cy="122" r="9"/><circle cx="59" cy="188" r="4.5"/><circle cx="294" cy="80" r="3.5"/><circle cx="155" cy="228" r="2.5"/></g>
  </svg>`;
  return host.content.firstElementChild;
}
