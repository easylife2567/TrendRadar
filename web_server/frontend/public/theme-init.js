// Apply the saved/system theme before Vue starts, without an inline CSP exception.
;(function () {
  var saved = localStorage.getItem('trendradar_theme')
  var theme =
    saved === 'dark' || saved === 'light'
      ? saved
      : window.matchMedia('(prefers-color-scheme: light)').matches
        ? 'light'
        : 'dark'
  document.documentElement.dataset.theme = theme
})()
