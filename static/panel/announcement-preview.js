// Le brouillon reste dans le navigateur jusqu'au clic sur Enregistrer.
for (const form of document.querySelectorAll("form[data-announcement]")) {
  const field = form.elements.message;
  const preview = form.querySelector(".sample-text");
  function update() {
    const template = field.value.trim() || field.placeholder;
    const expand = part => part.replace(/{(membre|serveur|total)}/g, (_, key) => form.dataset[key]);
    // Balises de gras usuelles des annonces Discord. Les noms restent du texte.
    const parts = template.split(/(\*\*[^*]+\*\*)/g);
    preview.replaceChildren(...parts.map((part, index) => {
      if (index % 2 === 0) return expand(part);
      const strong = document.createElement("strong");
      strong.textContent = expand(part.slice(2, -2));
      return strong;
    }));
  }
  field.addEventListener("input", update);
  update();
}
