import type { Weather } from './types'

// Dishes that every city has at least one of. Short enough for one line on a phone, so that
// nothing moves when one arrives.
const FOR_WEATHER = {
  rain: 'Rainy day. Get me a hot vada',
  hot: 'Hot out. A light salad or chaat',
  cold: 'Cold out. Warm dal or khichdi',
}

/** Requests to tap on an empty chat, by local hour and weather. One is always Hinglish. */
export function starters(hour: number, weather: Weather = null): string[] {
  const picks = byHour(hour)
  if (weather) picks[1] = FOR_WEATHER[weather]
  return picks
}

function byHour(hour: number): string[] {
  if (hour >= 5 && hour < 11)
    return ['Breakfast under ₹200', 'Something light that arrives soon', 'Garam idli ya dosa mangwa do']
  if (hour >= 11 && hour < 16)
    return ['A filling lunch under ₹300', 'Biryani from a well rated place', 'Kuch teekha khilao, 300 ke andar']
  if (hour >= 16 && hour < 19)
    return ['A snack for under ₹150', 'Something crispy under ₹200', 'Chai ke saath kuch chatpata chahiye']
  if (hour >= 19 && hour < 23)
    return ['Dinner for two under ₹600', 'North Indian, not too spicy', 'Aaj dinner mein paneer khana hai']
  return ['Something quick, I am hungry', 'A light late meal', 'Raat ko kuch halka khilao']
}
