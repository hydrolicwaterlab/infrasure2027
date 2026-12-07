document.querySelectorAll("tr[data-payment-dialog]").forEach((row) => {
  const dialog = document.getElementById(row.dataset.paymentDialog);
  const trigger = row.querySelector(".admin-payment-open");
  if (!dialog || !trigger) return;

  row.addEventListener("click", () => {
    trigger.focus({ preventScroll: true });
    dialog.showModal();
  });

  dialog.addEventListener("close", () => trigger.focus({ preventScroll: true }));
});
