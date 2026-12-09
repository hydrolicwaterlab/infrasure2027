const dialog = document.getElementById("payment-confirmation");
const trigger = document.getElementById("open-payment-confirmation");
const cancel = document.getElementById("cancel-payment-confirmation");
const form = dialog.querySelector("form");
const input = form.querySelector("input");
const submit = form.querySelector("button[type='submit']");

const updateSubmit = () => {
  submit.disabled = !input.validity.valid;
};

trigger.addEventListener("click", () => dialog.showModal());
cancel.addEventListener("click", () => dialog.close());
input.addEventListener("input", updateSubmit);
dialog.addEventListener("close", () => {
  form.reset();
  updateSubmit();
  trigger.focus();
});
