const grid = document.getElementById('matrix');
function draw(mode) {
  grid.replaceChildren();
  for (let row = 0; row < 8; row++) {
    for (let col = 0; col < 8; col++) {
      const cell = document.createElement('span');
      cell.className = mode === 'full' || col <= row ? 'cell on' : 'cell';
      grid.append(cell);
    }
  }
  const caption = mode === 'full' ? 'Each position can see every token.' : 'Each position can see itself and earlier tokens.';
  grid.setAttribute('aria-label', caption);
  document.getElementById('caption').textContent = caption;
}
document.querySelector('fieldset').addEventListener('change', event => draw(event.target.value));
draw(document.querySelector('input:checked').value);
