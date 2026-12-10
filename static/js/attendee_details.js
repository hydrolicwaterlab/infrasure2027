const attendeeDetails = document.getElementById("attendee-details");
const closeAttendeeDetails = document.getElementById("close-attendee-details");

attendeeDetails.addEventListener("close", () => {
  history.replaceState(history.state, "", closeAttendeeDetails.href);
  const returnTarget = document.getElementById("selected-attendee-link")
    || document.querySelector('input[name="q"]');
  returnTarget.focus();
});

closeAttendeeDetails.addEventListener("click", (event) => {
  event.preventDefault();
  attendeeDetails.close();
});

attendeeDetails.removeAttribute("open");
attendeeDetails.showModal();
