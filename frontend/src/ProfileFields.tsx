import { type Diet, label, type Meta, type User } from "./api";

export interface ProfileForm {
  name: string;
  diet: Diet;
  allergens: string[];
  budget: string;
  city: string;
  locality: string;
}

export const emptyProfile = (meta: Meta): ProfileForm => ({
  name: "",
  diet: "nonveg",
  allergens: [],
  budget: "",
  city: Object.keys(meta.cities)[0] ?? "Bengaluru",
  locality: "City Centre",
});

export const fromUser = (u: User): ProfileForm => ({
  name: u.name,
  diet: u.diet,
  allergens: u.allergens,
  budget: u.default_budget?.toString() ?? "",
  city: u.city,
  locality: u.locality,
});

export const toBody = (f: ProfileForm) => ({
  name: f.name.trim(),
  diet: f.diet,
  allergens: f.allergens,
  city: f.city,
  locality: f.locality,
  ...(f.budget ? { default_budget: Number(f.budget) } : {}),
});

const DIET_LABEL: Record<Diet, string> = {
  nonveg: "Everything",
  eggetarian: "Veg + egg",
  veg: "Vegetarian",
  jain: "Jain",
};

const chip =
  "inline-flex min-h-11 cursor-pointer items-center rounded-full border border-line bg-card px-4 text-sm font-semibold capitalize has-focus-visible:outline-3 has-focus-visible:outline-offset-2 has-focus-visible:outline-turmeric";

export function ProfileFields(props: { meta: Meta; form: ProfileForm; onChange: (f: ProfileForm) => void }) {
  const { meta, form } = props;
  const set = (patch: Partial<ProfileForm>) => props.onChange({ ...form, ...patch });
  const options = [...meta.allergens, ...form.allergens.filter((a) => !meta.allergens.includes(a))];
  return (
    <div className="space-y-5">
      <div>
        <label className="label" htmlFor="name">
          Your name
        </label>
        <input
          id="name"
          className="field"
          autoComplete="name"
          maxLength={100}
          value={form.name}
          onChange={(e) => set({ name: e.target.value })}
        />
      </div>

      <fieldset>
        <legend className="label">What do you eat?</legend>
        <div className="flex flex-wrap gap-2">
          {meta.diets.map((d) => (
            <label key={d} className={`${chip} has-checked:border-leaf has-checked:bg-leaf has-checked:text-white`}>
              <input type="radio" name="diet" className="sr-only" checked={form.diet === d} onChange={() => set({ diet: d })} />
              {DIET_LABEL[d]}
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset>
        <legend className="label">Allergies</legend>
        <p className="mb-2 text-sm text-muted">Dishes with these are blocked for every order.</p>
        <div className="flex flex-wrap gap-2">
          {options.map((a) => (
            <label key={a} className={`${chip} has-checked:border-chilli has-checked:bg-chilli-soft has-checked:text-chilli`}>
              <input
                type="checkbox"
                className="sr-only"
                checked={form.allergens.includes(a)}
                onChange={(e) =>
                  set({ allergens: e.target.checked ? [...form.allergens, a] : form.allergens.filter((x) => x !== a) })
                }
              />
              {form.allergens.includes(a) ? "No " : ""}
              {label(a)}
            </label>
          ))}
        </div>
      </fieldset>

      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label className="label" htmlFor="city">
            City
          </label>
          <select
            id="city"
            className="field"
            value={form.city}
            onChange={(e) => set({ city: e.target.value, locality: meta.cities[e.target.value]?.[0] ?? "" })}
          >
            {Object.keys(meta.cities).map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="locality">
            Deliver to
          </label>
          <select id="locality" className="field" value={form.locality} onChange={(e) => set({ locality: e.target.value })}>
            {(meta.cities[form.city] ?? []).map((l) => (
              <option key={l}>{l}</option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <label className="label" htmlFor="budget">
          Usual budget per order, in ₹ (optional)
        </label>
        <input
          id="budget"
          className="field"
          type="number"
          inputMode="numeric"
          min={1}
          max={100000}
          value={form.budget}
          onChange={(e) => set({ budget: e.target.value })}
        />
      </div>
    </div>
  );
}
