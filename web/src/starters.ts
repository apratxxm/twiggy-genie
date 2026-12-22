/** Requests to tap on an empty chat, by local hour. One is always Hinglish. */
export function starters(hour: number): string[] {
  if (hour >= 5 && hour < 11)
    return ['Breakfast under ₹200', 'Something light that arrives soon', 'Garam idli ya dosa mangwa do']
  if (hour >= 11 && hour < 16)
    return ['A filling lunch under ₹300', 'Biryani from a well rated place', 'Kuch teekha khilao, 300 ke andar']
  if (hour >= 16 && hour < 19)
    return ['A snack for under ₹150', 'Something sweet', 'Chai ke saath kuch chatpata chahiye']
  if (hour >= 19 && hour < 23)
    return ['Dinner for two under ₹600', 'North Indian, not too spicy', 'Aaj dinner mein paneer khana hai']
  return ['Something quick, I am hungry', 'A light late meal', 'Raat ko kuch halka khilao']
}
