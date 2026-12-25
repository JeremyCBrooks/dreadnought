"use strict";

// Show which commit the server was built from in the page's #version element.
fetch("/version")
  .then((r) => r.json())
  .then(({ commit, label }) => {
    const el = document.getElementById("version");
    el.textContent = label;
    el.title = commit ?? "";
  })
  .catch(() => {}); // it is only a label: the page works without it
