"use strict";

const imageInput = document.querySelector("#image");
const preview = document.querySelector("#preview");
const fileLabel = document.querySelector("#file-label");
const analyzeButton = document.querySelector("#analyze");
const status = document.querySelector("#status");
const results = document.querySelector("#results");
const books = document.querySelector("#books");
const detected = document.querySelector("#detected");
const downloadStatus = document.querySelector("#download-status");
const bookDetails = new WeakMap();
let previewUrl = null;
let ocrLines = [];
let deletionWarning = "";

imageInput.addEventListener("change", () => {
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
  results.hidden = true;
  books.replaceChildren();
  detected.replaceChildren();
  ocrLines = [];
  deletionWarning = "";
  downloadStatus.textContent = "";
  status.textContent = "";
  const file = imageInput.files[0];
  analyzeButton.disabled = !file;
  fileLabel.textContent = file ? file.name : "Photo";
  preview.hidden = !file;
  if (file) {
    previewUrl = URL.createObjectURL(file);
    preview.src = previewUrl;
  } else {
    preview.removeAttribute("src");
  }
});

function addBook(book = { titre: "", auteur: "" }) {
  const row = document.createElement("tr");
  bookDetails.set(row, { sources: [...(book.sources || [])], warnings: [...(book.warnings || [])] });
  for (const [field, label] of [["titre", "Titre"], ["auteur", "Auteur"]]) {
    const cell = document.createElement("td");
    const input = document.createElement("input");
    input.value = book[field].toLocaleUpperCase("fr-FR");
    input.dataset.field = field;
    input.setAttribute("aria-label", label);
    input.placeholder = label;
    input.addEventListener("blur", () => { input.value = input.value.toLocaleUpperCase("fr-FR"); });
    cell.append(input);
    row.append(cell);
  }
  updateBookDetails(row);
  const cell = document.createElement("td");
  const remove = document.createElement("button");
  remove.type = "button";
  remove.textContent = "×";
  remove.setAttribute("aria-label", "Supprimer ce livre");
  remove.addEventListener("click", () => row.remove());
  cell.append(remove);
  row.append(cell);
  books.append(row);
}

function updateBookDetails(row) {
  const details = bookDetails.get(row);
  const description = [...details.warnings, ...details.sources.map(source => `OCR : ${source}`)].join("\n");
  for (const input of row.querySelectorAll("input")) {
    input.title = description;
    if (description) input.setAttribute("aria-description", description);
    else input.removeAttribute("aria-description");
    input.classList.toggle("uncertain", details.warnings.length > 0);
  }
}

function showDetected(lines) {
  detected.replaceChildren();
  for (const line of lines) {
    const item = document.createElement("p");
    item.textContent = line;
    detected.append(item);
  }
}

async function suggestBooks() {
  results.inert = true;
  status.textContent = "GPT-4.1…" + deletionWarning;
  try {
    const response = await fetch("/api/suggest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lines: ocrLines })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "La génération des suggestions a échoué.");
    books.replaceChildren();
    if (data.books.length) data.books.forEach(addBook);
    else addBook();
    status.textContent = deletionWarning;
    await completeAuthors();
  } catch (error) {
    status.textContent = `Suggestions indisponibles : ${error.message || "erreur inconnue"}. OCR disponible.` + deletionWarning;
  } finally {
    results.inert = false;
  }
}

async function completeAuthors() {
  const rows = [...books.rows];
  const missing = [];
  rows.forEach((row, id) => {
    const title = row.querySelector('[data-field="titre"]').value.trim();
    const author = row.querySelector('[data-field="auteur"]').value.trim();
    if (title && !author) {
      missing.push({
        id,
        titre: title,
        sources: bookDetails.get(row).sources,
      });
    }
  });
  if (!missing.length) {
    status.textContent = deletionWarning;
    return;
  }
  results.inert = true;
  status.textContent = `Auteurs · GPT-4.1…` + deletionWarning;
  try {
    const response = await fetch("/api/authors", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ books: missing })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "La recherche des auteurs a échoué.");
    for (const item of data.authors) {
      const row = rows[item.id];
      const author = row.querySelector('[data-field="auteur"]');
      if (item.auteur && !author.value.trim()) {
        author.value = item.auteur.toLocaleUpperCase("fr-FR");
        bookDetails.get(row).warnings.push("Auteur proposé par GPT-4.1 à partir du titre : à vérifier");
        updateBookDetails(row);
      }
    }
    status.textContent = deletionWarning;
  } catch (error) {
    status.textContent = `Auteurs non complétés : ${error.message || "erreur inconnue"}. Les lignes existantes sont conservées.` + deletionWarning;
  } finally {
    results.inert = false;
  }
}

function readFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = () => reject(new Error("Impossible de lire l'image."));
    reader.readAsDataURL(file);
  });
}

analyzeButton.addEventListener("click", async () => {
  const file = imageInput.files[0];
  if (!file) return;
  if (!["image/jpeg", "image/png"].includes(file.type)) {
    status.textContent = "Choisissez une image JPG ou PNG.";
    return;
  }
  if (file.size > 15 * 1024 * 1024 || file.size === 0) {
    status.textContent = "L'image doit faire moins de 15 Mo et ne pas être vide.";
    return;
  }
  analyzeButton.disabled = true;
  imageInput.disabled = true;
  results.hidden = true;
  books.replaceChildren();
  detected.replaceChildren();
  ocrLines = [];
  deletionWarning = "";
  status.textContent = "Analyse de la photo par Content Understanding en cours…";
  try {
    const image = await readFile(file);
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "L'analyse a échoué.");
    ocrLines = data.lines;
    showDetected(ocrLines);
    addBook();
    results.hidden = false;
    if (!data.deleted) {
      deletionWarning = " La suppression du résultat OCR Azure n'a pas été confirmée ; il peut être conservé jusqu'à 24 h.";
    }
    if (ocrLines.length) await suggestBooks();
    else status.textContent = "Aucun texte détecté. Saisissez les livres manuellement." + deletionWarning;
  } catch (error) {
    status.textContent = error.message || "L'analyse a échoué.";
  } finally {
    imageInput.disabled = false;
    analyzeButton.disabled = !imageInput.files.length;
  }
});

document.querySelector("#add").addEventListener("click", () => addBook());
document.querySelector("#download").addEventListener("click", async event => {
  const button = event.currentTarget;
  const rows = [];
  for (const row of books.rows) {
    const title = row.querySelector('[data-field="titre"]').value;
    const author = row.querySelector('[data-field="auteur"]').value;
    if (title.trim() || author.trim()) rows.push([title.trim().toLocaleUpperCase("fr-FR"), author.trim().toLocaleUpperCase("fr-FR")]);
  }
  button.disabled = true;
  downloadStatus.textContent = "Enregistrement du CSV…";
  try {
    const response = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rows })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "L'enregistrement a échoué.");
    downloadStatus.textContent = `CSV enregistré : ${data.path}`;
  } catch (error) {
    downloadStatus.textContent = `Téléchargement impossible : ${error.message || "erreur inconnue"}.`;
  } finally {
    button.disabled = false;
  }
});
