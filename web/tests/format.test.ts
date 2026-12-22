import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { avoidingLine, TRACKED_ALLERGENS } from '../src/format'
import { starters } from '../src/starters'

it('offers the allergens rules.py tracks', () => {
  const rules = readFileSync(new URL('../../twiggy/rules.py', import.meta.url), 'utf8')
  const tracked = /TRACKED = frozenset\(\{([^}]*)\}\)/.exec(rules)![1].match(/\w+/g)!
  expect([...TRACKED_ALLERGENS].sort()).toEqual(tracked.sort())
})

it('says what the bill avoids, and what it cannot check', () => {
  expect(avoidingLine(['peanut', 'tree_nut', 'mustard'])).toEqual({ checked: 'No peanut, no tree nut', unchecked: 'mustard' })
})

it('always has one Hinglish starter', () => {
  for (let hour = 0; hour < 24; hour++) {
    expect(starters(hour)).toHaveLength(3)
    expect(starters(hour).some((s) => /kuch|mangwa|hai|khilao/i.test(s))).toBe(true)
  }
})
