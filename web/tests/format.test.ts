import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { avoidingLine, cardAvoiding, TRACKED_ALLERGENS } from '../src/format'
import { starters } from '../src/starters'

it('offers the allergens rules.py tracks', () => {
  const rules = readFileSync(new URL('../../twiggy/rules.py', import.meta.url), 'utf8')
  const tracked = /TRACKED = frozenset\(\{([^}]*)\}\)/.exec(rules)![1].match(/\w+/g)!
  expect([...TRACKED_ALLERGENS].sort()).toEqual(tracked.sort())
})

it('says what the bill avoids, and what it cannot check', () => {
  expect(avoidingLine(['peanut', 'tree_nut', 'mustard'])).toEqual({ checked: 'No peanut, no tree nut', unchecked: 'mustard' })
})

it('says on the order card what is avoided, or that nothing is', () => {
  expect(cardAvoiding(['peanut'])).toBe('No peanut')
  expect(cardAvoiding([])).toBe('Not avoiding any food')
  expect(cardAvoiding(['mustard'])).toBe('Not avoiding any food we can check')
})

it('always has one Hinglish starter', () => {
  for (let hour = 0; hour < 24; hour++) {
    for (const weather of [null, 'rain', 'hot', 'cold'] as const) {
      expect(starters(hour, weather)).toHaveLength(3)
      expect(starters(hour, weather).some((s) => /kuch|mangwa|hai|khilao/i.test(s))).toBe(true)
    }
  }
})

it('turns one starter into a weather one', () => {
  const plain = starters(13)
  for (const weather of ['rain', 'hot', 'cold'] as const) {
    const changed = starters(13, weather).filter((s, i) => s !== plain[i])
    expect(changed).toHaveLength(1)
  }
  expect(starters(13, 'rain')[1]).toMatch(/rain/i)
})
