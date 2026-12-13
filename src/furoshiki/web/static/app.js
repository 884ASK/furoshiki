// Small helpers; the pages work without them except the progress page.
(function () {
  // upload: send as soon as files are chosen or dropped
  const drop = document.getElementById("drop");
  if (drop) {
    const input = document.getElementById("file");
    input.addEventListener("change", () => input.files.length && drop.submit());
    ["dragenter", "dragover"].forEach(e => drop.addEventListener(e, () => drop.classList.add("over")));
    ["dragleave", "drop"].forEach(e => drop.addEventListener(e, () => drop.classList.remove("over")));
  }
  // policy: "細かく直す" shows the selects; the look of each label kind follows its radio
  const form = document.getElementById("policy");
  const edit = document.getElementById("edit");
  if (form && edit) edit.addEventListener("change", () => form.classList.toggle("editing", edit.checked));
  const looks = () => document.querySelectorAll("table.looks tr[data-kind]").forEach(tr => {
    const k = tr.dataset.kind;
    const on = !!document.querySelector(`input[name="real|${k}"][value="1"]:checked`);
    document.querySelectorAll(`table.policy tr[data-kind="${k}"]`).forEach(r => r.classList.toggle("real", on));
  });
  document.querySelectorAll('table.looks input[type="radio"]').forEach(r => r.addEventListener("change", looks));
  looks();
  // policy: show the fields that belong to the chosen method
  document.querySelectorAll("select.method").forEach(sel =>
    sel.addEventListener("change", () => { sel.closest("tr").dataset.method = sel.value; }));
  // progress page: poll the job, then go on
  const job = document.getElementById("job");
  if (job) {
    const name = job.dataset.name;
    const tick = async () => {
      const r = await fetch(`/p/${encodeURIComponent(name)}/job`);
      const j = await r.json();
      document.getElementById("job-msg").textContent = j.msg || "";
      document.getElementById("job-bar").style.width = `${Math.round((j.frac || 0) * 100)}%`;
      if (j.state === "done") {
        location.href = `/p/${encodeURIComponent(name)}/${j.kind === "propose" ? "policy" : "result"}`;
      } else if (j.state === "error") {
        const e = document.getElementById("job-err"); e.hidden = false; e.textContent = j.error;
      } else if (j.state !== "none") {
        setTimeout(tick, 700);
      }
    };
    tick();
  }
})();
