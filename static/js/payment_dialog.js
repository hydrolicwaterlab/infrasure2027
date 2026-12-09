document.querySelectorAll("tr[data-payment-dialog]").forEach((row) => {
  const dialog = document.getElementById(row.dataset.paymentDialog);
  const trigger = row.querySelector(".admin-payment-open");
  if (!dialog || !trigger) return;

  const open = () => {
    trigger.focus({ preventScroll: true });
    dialog.showModal();
  };

  row.addEventListener("click", open);
  dialog.addEventListener("close", () => trigger.focus({ preventScroll: true }));
  if (dialog.hasAttribute("data-open-payment-report")) open();
});
