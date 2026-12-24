import { mkdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test as base, type Page } from '@playwright/test'

const SHOTS = process.env.SHOTS || join(tmpdir(), 'twiggy-shots')

// Any CSP violation or crash fails the test.
const test = base.extend<{ problems: string[] }>({
  problems: [
    async ({ page }, use) => {
      const problems: string[] = []
      page.on('pageerror', (e) => problems.push(e.message))
      page.on('console', (m) => {
        if (/Content Security Policy|Refused to/.test(m.text())) problems.push(m.text())
      })
      await use(problems)
      expect(problems).toEqual([])
    },
    { auto: true },
  ],
})

const phone = (page: Page) => page.viewportSize()!.width < 860

async function shot(page: Page, name: string, fullPage = false) {
  mkdirSync(SHOTS, { recursive: true })
  await page.evaluate(() => document.fonts.ready)
  await page.waitForTimeout(300)
  await page.screenshot({ path: join(SHOTS, `${name}-${page.viewportSize()!.width}.png`), fullPage })
}

async function signUp(page: Page, options: { allergens?: string[]; other?: string; budget?: string; diet?: string } = {}) {
  const email = `t${Date.now()}${Math.random().toString(36).slice(2, 7)}@example.com`
  await page.goto('/')
  await page.getByRole('button', { name: 'Create an account' }).click()
  await page.getByLabel('Email').fill(email)
  await page.getByLabel(/Password/).fill('a long password')
  await page.getByRole('button', { name: 'Create account' }).click()
  await page.getByLabel(options.diet ?? 'Vegetarian', { exact: true }).check()
  for (const name of options.allergens ?? []) await page.getByLabel(name, { exact: true }).check()
  if (options.other) await page.getByLabel(/Anything else/).fill(options.other)
  await page.getByLabel('City').selectOption('Bengaluru')
  await page.getByLabel('Delivery address').fill('14, 2nd Cross, Indiranagar, Bengaluru 560038')
  if (options.budget) await page.getByLabel(/Budget/).fill(options.budget)
  await page.getByRole('button', { name: 'Save and start' }).click()
  await expect(page.getByRole('heading', { name: 'What would you like to eat?' })).toBeVisible()
  return email
}

const box = (page: Page) => page.getByLabel('Message to Genie')
const send = async (page: Page, text: string) => {
  // wait out the previous turn
  const newChat = page.getByRole('button', { name: 'New chat' })
  if (await newChat.count()) await expect(newChat).toBeEnabled()
  await box(page).fill(text)
  await box(page).press('Enter')
}
const card = (page: Page) => page.getByRole('region', { name: 'Confirm your order' })
const yes = (page: Page) => card(page).getByRole('button', { name: /^Yes/ })

/** The bill: beside the chat on a wide screen, in a sheet on a phone. */
async function openBill(page: Page) {
  if (phone(page)) await page.getByRole('button', { name: /^Your (bill|order)/ }).click()
}
async function closeBill(page: Page) {
  if (phone(page)) await page.getByRole('button', { name: 'Close' }).click()
}

async function noOverflow(page: Page) {
  const width = page.viewportSize()!
  await page.setViewportSize({ width: 320, height: 700 })
  await page.waitForTimeout(150)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.setViewportSize(width)
  await page.waitForTimeout(150)
}

test('sign up, set up a profile, order with yes, and track it', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Twiggy Genie' })).toBeVisible()
  await shot(page, '01-login')
  await noOverflow(page)
  await page.getByRole('button', { name: 'Create an account' }).click()
  await page.getByLabel('Email').fill(`first${Date.now()}${Math.random()}@example.com`)
  await page.getByLabel(/Password/).fill('a long password')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('heading', { name: 'Before your first order' })).toBeVisible()
  await shot(page, '02-first-run', true)
  await noOverflow(page)
  await page.getByLabel('Vegetarian', { exact: true }).check()
  await page.getByLabel('Peanut', { exact: true }).check()
  await page.getByLabel(/Anything else/).fill('mustard')
  await page.getByLabel('City').selectOption('Bengaluru')
  await page.getByLabel('Delivery address').fill('14, 2nd Cross, Indiranagar, Bengaluru 560038')
  await page.getByRole('button', { name: 'Save and start' }).click()
  await expect(page.getByRole('heading', { name: 'What would you like to eat?' })).toBeVisible()
  await shot(page, '03-chat-empty')
  await noOverflow(page)

  await send(page, 'masala dosa, no peanuts')
  await expect(yes(page)).toBeEnabled()
  await shot(page, '04-card-order')
  await noOverflow(page)
  await page.locator('.tool summary').first().click()
  await page.locator('.tool').first().scrollIntoViewIfNeeded()
  await shot(page, '05-tool-open', true)
  await openBill(page)
  await expect(page.getByText(/Can't check for mustard/).first()).toBeVisible()
  await shot(page, '06-bill')
  if (await page.locator('dialog[open]').count()) {
    const size = page.viewportSize()!
    await page.setViewportSize({ width: 320, height: 700 })
    const over = await page.locator('dialog[open]').evaluate((d) => d.scrollWidth - d.clientWidth)
    expect(over).toBeLessThanOrEqual(0)
    await page.setViewportSize(size)
  }
  await closeBill(page)

  // mustard can't be checked, so the first yes asks again
  await yes(page).click()
  await expect(card(page).getByText(/We can't check these dishes for mustard/)).toBeVisible()
  await shot(page, '07-card-unverified')
  await yes(page).click()
  await expect(page.locator('.placed')).toBeVisible()
  await openBill(page)
  await expect(page.getByRole('list', { name: 'Order progress' })).toBeVisible()
  await shot(page, '08-tracking-placed')
  await expect(page.locator('.steps li.now')).toHaveText('Preparing', { timeout: 15_000 })
  await shot(page, '09-tracking-preparing')
  await expect(page.getByRole('button', { name: 'Cancel order' })).toBeHidden()
  await closeBill(page)
  await page.getByRole('link', { name: 'Orders', exact: true }).click()
  await expect(page.getByRole('list', { name: 'Order progress' })).toBeVisible()
  await shot(page, '10-orders-live')
  await noOverflow(page)
  await expect(page.locator('.good', { hasText: 'Delivered' })).toBeVisible({ timeout: 20_000 })
  await shot(page, '11-orders-delivered')
})

test('price cap, then no', async ({ page }) => {
  await signUp(page)
  await send(page, 'a dosa under 50')
  await expect(card(page).getByRole('heading', { name: /above your ₹50/ })).toBeVisible()
  await expect(card(page).getByText(/₹50/)).toHaveCount(1)
  await shot(page, '12-card-price-cap')
  await yes(page).click()
  await expect(card(page).getByRole('button', { name: 'Yes, place order' })).toBeEnabled()
  await card(page).getByRole('button', { name: 'No' }).click()
  await expect(page.locator('.from-genie').getByText('Not ordered. Your cart is still here.')).toBeVisible()
  await expect(card(page)).toHaveCount(0)
  await shot(page, '13-said-no')
})

test('second yes above 2000, typed', async ({ page }) => {
  await signUp(page, { budget: '400' })
  await send(page, 'order 10 paneer biryanis for the office')
  await expect(yes(page)).toBeEnabled()
  await send(page, 'yes')
  await expect(card(page).getByText('The total is above ₹2,000.')).toBeVisible()
  await expect(card(page).getByText('The total is above your budget.')).toBeVisible()
  await shot(page, '14-card-second')
  await expect(page.locator('.placed')).toHaveCount(0)
  await yes(page).click()
  await expect(page.locator('.placed')).toBeVisible()
  await openBill(page)
  await page.getByRole('button', { name: 'Cancel order' }).click()
  await expect(page.getByText('Order cancelled')).toBeVisible()
  await shot(page, '15-cancelled')
})

test('reload with a pending card, cart changes, and allergies said in chat', async ({ page }) => {
  await signUp(page)
  await send(page, 'kuch teekha khilao, no peanuts')
  await expect(yes(page)).toBeEnabled()
  await page.reload()
  await expect(yes(page)).toBeEnabled()
  await expect(page.locator('.from-user')).toHaveText(/kuch teekha/)
  await shot(page, '16-reloaded-pending')

  await openBill(page)
  await page.getByRole('button', { name: /^One more/ }).click()
  await expect(page.getByLabel(/^Quantity of/)).toHaveText('2')
  await closeBill(page)
  await expect(card(page).getByText(/this card is out of date/)).toBeVisible()
  await shot(page, '17-card-stale')

  await openBill(page)
  await page.getByRole('button', { name: /Stop avoiding peanut/ }).click()
  await expect(page.getByRole('button', { name: /Stop avoiding/ })).toBeHidden()
  await page.getByRole('button', { name: /^Remove/ }).click()
  await expect(page.getByText('Nothing on it yet.')).toBeVisible()
  await shot(page, '18-bill-empty')
  await closeBill(page)
})

test('a stale tab cannot approve a newer card', async ({ page, context }) => {
  await signUp(page)
  await send(page, 'dosa')
  await expect(yes(page)).toBeEnabled()
  const other = await context.newPage()
  await other.goto('/')
  await expect(yes(other)).toBeEnabled()
  await send(other, 'idli instead')
  await expect(other.locator('.from-user')).toHaveCount(2)
  await expect(yes(other)).toBeEnabled()

  await yes(page).click()
  await expect(page.getByText(/There was nothing new to confirm/)).toBeVisible()
  await expect(page.locator('.placed')).toHaveCount(0)
  await expect(card(page)).toHaveCount(1)
  await shot(page, '19-nothing-to-confirm')
  await yes(page).click()
  await expect(page.locator('.placed')).toBeVisible()
})

test('clarifying question, refusal with an alternative, tool errors', async ({ page }) => {
  await signUp(page, { diet: 'Non-vegetarian', allergens: ['Shellfish'] })
  await send(page, 'something nice')
  await expect(page.locator('.from-genie').getByText(/What are you in the mood for/)).toBeVisible()
  await shot(page, '20-clarifying')
  await send(page, 'I want prawn curry')
  await expect(page.locator('.tool .bad')).toBeVisible()
  await expect(yes(page)).toBeEnabled()
  await shot(page, '21-refusal-alternative')
  await send(page, 'try the closed place')
  await expect(page.getByText(/That place is closed/)).toBeVisible()
  await expect(card(page)).toHaveCount(0)
  await shot(page, '22-tool-error')
  await send(page, 'llm down')
  await expect(page.getByRole('alert').filter({ hasText: 'language model' })).toBeVisible()
  await shot(page, '23-llm-unavailable')
  await send(page, 'tools down')
  await expect(page.getByRole('alert').filter({ hasText: 'kitchen system' })).toBeVisible()
  await send(page, 'too many requests')
  await expect(page.getByText(/today's limit/)).toBeVisible()
  await expect(box(page)).toHaveValue('too many requests')
  await shot(page, '24-rate-limited')
})

test('slow turn locks the buttons, a second tab gets 409', async ({ page, context }) => {
  await signUp(page)
  await send(page, 'idli')
  await expect(yes(page)).toBeEnabled()
  const other = await context.newPage()
  await other.goto('/')
  await expect(yes(other)).toBeEnabled()

  await send(page, 'slow dosa please')
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()
  await expect(yes(page)).toBeDisabled()
  await shot(page, '25-working')

  await send(other, 'one more thing')
  await expect(other.getByText(/still being answered/)).toBeVisible()
  await expect(box(other)).toHaveValue('one more thing')
  await shot(other, '26-busy-409')
  // the other tab polls until the turn ends, then shows it
  await expect(other.locator('.from-user').last()).toHaveText(/slow dosa/, { timeout: 20_000 })
  await expect(yes(other)).toBeEnabled({ timeout: 20_000 })

  await page.reload()
  await expect(yes(page)).toBeEnabled({ timeout: 20_000 })
})

test('a reload during a turn polls until it ends', async ({ page }) => {
  await signUp(page)
  await send(page, 'slow dosa')
  await expect(page.getByText('Genie is working')).toBeVisible()
  await page.reload()
  await expect(page.getByText(/still working on your last message/)).toBeVisible()
  await shot(page, '27-busy-after-reload')
  await expect(yes(page)).toBeEnabled({ timeout: 20_000 })
})

test('a dropped stream is recovered with GET', async ({ page }) => {
  await signUp(page)
  await send(page, 'drop dosa')
  await expect(page.getByText(/The connection dropped/)).toBeVisible()
  await shot(page, '28-recovering')
  await expect(yes(page)).toBeEnabled({ timeout: 20_000 })
  await expect(page.locator('.from-user')).toHaveCount(1)

  await page.route('**/api/chat', (route) => (route.request().method() === 'POST' ? route.abort() : route.continue()))
  await send(page, 'never arrives')
  await expect(page.getByText(/didn't go through/)).toBeVisible()
  await expect(box(page)).toHaveValue('never arrives')
  await expect(page.locator('.from-user')).toHaveCount(1)
  await shot(page, '29-not-sent')
})

test('profile and MCP token', async ({ page, context, baseURL }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await signUp(page, { other: 'mustard' })
  await page.getByRole('link', { name: 'Profile' }).click()
  await expect(page.getByText(/We can't check dishes for mustard/)).toBeVisible()
  await shot(page, '30-profile', true)
  await noOverflow(page)
  await page.getByRole('button', { name: 'Create token' }).click()
  await expect(page.getByText('It is shown only once.')).toBeVisible()
  const command = page.getByLabel('Claude Code command')
  await expect(command).toContainText(`claude mcp add --transport http twiggy ${baseURL}/mcp`)
  await expect(command).toContainText('Bearer mock_')
  await page.getByRole('button', { name: 'Copy' }).first().click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(/^mock_/)
  await page.getByRole('heading', { name: /your own assistant/ }).scrollIntoViewIfNeeded()
  await shot(page, '31-token', true)
  await noOverflow(page)
  await page.getByRole('button', { name: 'Revoke token' }).click()
  await expect(page.getByText('Token revoked.', { exact: false })).toBeVisible()
  await expect(command).toContainText('YOUR_TOKEN')
  await page.getByRole('button', { name: 'Log out' }).click()
  await expect(page.getByRole('button', { name: 'Log in' })).toBeVisible()
  await page.getByLabel('Email').fill('nobody@example.com')
  await page.getByLabel('Password').fill('wrong password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Wrong email or password.')
  await shot(page, '32-login-error')
})

test('a friend adds to the bill from a shared link', async ({ page, browser, baseURL }) => {
  await signUp(page)
  await send(page, 'dosa')
  await expect(yes(page)).toBeEnabled()
  await openBill(page)
  await page.getByRole('button', { name: 'Share with friends' }).click()
  const url = await page.getByLabel('Link for friends').inputValue()

  const context = await browser.newContext({ baseURL, viewport: page.viewportSize()! })
  const friend = await context.newPage()
  await friend.goto(url)
  await friend.getByRole('button', { name: /^Add / }).first().click()
  await expect(friend.getByText('First type your name')).toBeVisible()
  await friend.getByLabel('Your name').fill('आशा')
  await friend.getByRole('button', { name: /^Add / }).first().click()
  await expect(friend.getByRole('region', { name: 'Added by friends' })).toContainText('आशा')
  await shot(friend, '19-friend')
  await noOverflow(friend)

  await expect(page.getByText('आशा added 1')).toBeVisible({ timeout: 10_000 })
  await shot(page, '20-bill-shared')
  await page.getByRole('button', { name: 'Stop sharing' }).click()
  await expect(friend.getByRole('heading', { name: 'Link closed' })).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('आशा added 1')).toBeVisible() // still on the bill
  await context.close()
})
