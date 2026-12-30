const menu = document.querySelector('#toggle')
const navigation = document.querySelector('#links')
for (const link of navigation.querySelectorAll('a')) {
  if (!link.hash && link.pathname === location.pathname.replace(/\/$/, '')) {
    link.setAttribute('aria-current', 'page')
  }
}
function setMenu(open) {
  menu.setAttribute('aria-expanded', String(open))
  menu.textContent = open ? 'Close menu' : 'Menu'
}
menu.hidden = false
menu.onclick = () => setMenu(menu.getAttribute('aria-expanded') !== 'true')
navigation.onclick = () => setMenu(false)
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
    setMenu(false)
    menu.focus()
  }
})
function reveal() {
  if (location.pathname === '/' && location.hash === '#about') {
    location.replace('/about')
    return
  }
  const target = document.getElementById(location.hash.slice(1))
  if (target instanceof HTMLDetailsElement) {
    target.open = true
    target.scrollIntoView()
  }
}
window.addEventListener('hashchange', reveal)
reveal()
