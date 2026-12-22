import { useState, type FormEvent } from 'react'
import { api } from '../api'
import { allergenName, CITIES, DIETS, list, TRACKED_ALLERGENS } from '../format'
import type { Profile } from '../types'

interface Props {
  profile: Profile
  first: boolean
  onSaved: (profile: Profile) => void
}

export function ProfileForm({ profile, first, onSaved }: Props) {
  // A new account has a default diet the person never chose, so nothing is preselected.
  const [diet, setDiet] = useState(first ? '' : profile.diet)
  const [allergens, setAllergens] = useState(() => profile.allergens.filter((a) => TRACKED_ALLERGENS.includes(a)))
  const [other, setOther] = useState(() =>
    [...profile.allergens.filter((a) => !TRACKED_ALLERGENS.includes(a)), ...profile.unknown_allergens].join(', '),
  )
  const [city, setCity] = useState(profile.city ?? '')
  const [address, setAddress] = useState(profile.address ?? '')
  const [budget, setBudget] = useState(profile.budget?.toString() ?? '')
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setResult(null)
    try {
      const typed = other.split(',').map((a) => a.trim().slice(0, 40))
      const saved = await api.saveProfile({
        diet,
        allergens: [...allergens, ...typed.filter(Boolean)],
        city,
        address: address.trim(),
        budget: budget === '' ? null : Number(budget),
      })
      setOther(
        [...saved.allergens.filter((a) => !TRACKED_ALLERGENS.includes(a)), ...saved.unknown_allergens].join(', '),
      )
      setAllergens(saved.allergens.filter((a) => TRACKED_ALLERGENS.includes(a)))
      setResult({ ok: true, text: 'Saved.' })
      onSaved(saved)
    } catch (e) {
      setResult({ ok: false, text: (e as Error).message })
    }
    setBusy(false)
  }

  return (
    <form onSubmit={submit} className="form" onChange={() => setResult(null)}>
      <fieldset>
        <legend>What do you eat?</legend>
        {DIETS.map((d) => (
          <label key={d.value} className="check">
            <input type="radio" name="diet" required checked={diet === d.value} onChange={() => setDiet(d.value)} />
            {d.label}
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend>Any allergies?</legend>
        <div className="checks">
          {TRACKED_ALLERGENS.map((a) => (
            <label key={a} className="check">
              <input
                type="checkbox"
                checked={allergens.includes(a)}
                onChange={(e) => setAllergens(e.target.checked ? [...allergens, a] : allergens.filter((x) => x !== a))}
              />
              {allergenName(a)[0].toUpperCase() + allergenName(a).slice(1)}
            </label>
          ))}
        </div>
        <label>
          Anything else, separated by commas
          <input value={other} maxLength={200} onChange={(e) => setOther(e.target.value)} />
        </label>
        {profile.unknown_allergens.length > 0 && (
          <p className="warn">
            We can't check dishes for {list(profile.unknown_allergens)}. Dishes aren't filtered for this, and each order
            asks you twice.
          </p>
        )}
      </fieldset>
      <label>
        City
        <select required value={city} onChange={(e) => setCity(e.target.value)}>
          <option value="" disabled>
            Choose a city
          </option>
          {CITIES.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      <label>
        Delivery address
        <textarea required rows={3} maxLength={300} value={address} autoComplete="street-address" onChange={(e) => setAddress(e.target.value)} />
      </label>
      <label>
        Budget per order in ₹ (optional)
        <input type="number" inputMode="numeric" min={0} max={1000000} step={1} value={budget} onChange={(e) => setBudget(e.target.value)} />
      </label>
      {result && (
        <p className={result.ok ? 'good' : 'bad'} role={result.ok ? 'status' : 'alert'}>
          {result.text}
        </p>
      )}
      <button type="submit" className="button primary" disabled={busy}>
        {first ? 'Save and start' : 'Save'}
      </button>
    </form>
  )
}
