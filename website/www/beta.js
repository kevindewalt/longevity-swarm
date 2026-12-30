function enableCopy(button, message) {
  const status = button.nextElementSibling
  button.hidden = false
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(message.textContent)
      status.textContent = 'Copied!'
    } catch {
      const selection = window.getSelection()
      selection?.selectAllChildren(message)
      status.textContent = selection?.toString() === message.textContent
        ? 'Prompt selected. Copy it manually.'
        : 'Select the prompt and link above, then copy them.'
    }
  }
}
const copy = document.querySelector('#copy')
if (copy) enableCopy(copy, document.querySelector('#message'))
