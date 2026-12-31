/** The support companion (CitizenSupportCompanion) listens for this event. */
export const openSahayak = () => {
  window.dispatchEvent(new CustomEvent('loksuno:open-sahayak'))
}
