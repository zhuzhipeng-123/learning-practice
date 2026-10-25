const navigationMore = document.querySelector('.navigation-more');
if (navigationMore) {
  if (navigationMore.querySelector('[aria-current="page"]')) navigationMore.classList.add('has-current');
  document.addEventListener('click', event => {
    if (!navigationMore.contains(event.target)) navigationMore.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && navigationMore.open) {
      navigationMore.open = false;
      navigationMore.querySelector('summary').focus();
    }
  });
}
