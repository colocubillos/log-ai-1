# Input validation plan (onboarding and profile)

How apps like MyFitnessPal, Noom, Cronometer and Apple Health do it: keep the user moving, check ranges instead of blocking typing, and show errors only after a field is left. Units convert silently. Nothing is trusted on the client alone.

## Done (app, onboarding)
- Typing is filtered to digits (age, ft and in are whole numbers; weight and height allow one decimal point).
- Ranges: age 13-120, weight 30-300 kg, height 100-250 cm. Lbs and ft/in are checked after conversion, and the message uses the unit on screen.
- An error shows only after the field loses focus. The button stays disabled and the live targets preview stays blank until all fields are valid.

## Next
1. **Server is the authority.** `ProfileUpdate` in `logai-server/app/models/schemas.py` has no limits today, so a bad client can store weight = -5. Add `Field(ge=, le=)` with the same ranges, tests first, 422 on violation. Then the app maps a 422 to the field message.
2. **One shared range table.** Keep the numbers in one place per side (app constant, server schema) and note the link; no codegen for now.
3. **Soft warnings (later).** Odd but possible values (BMI under 15 or over 50) get a "Is this right?" confirm instead of a block.
4. **Edit profile.** `edit-profile.tsx` reuses the same checks; extract the range helpers when it is touched.
5. **Sign-up.** Raise the Supabase minimum password length above 6 and show Supabase's own error text. Add a forgot-password link after the demo.
6. **Names.** Display name is not unique on purpose. Trim it and cap it at 60 characters in the schema.
7. **Date of birth (after the demo).** Add a `birth_date` column on `profiles` (migration), compute age from it in the goal calculation, keep `age` only as a fallback for existing rows. It stays current across birthdays and gives a stronger age gate if one is needed. Treat it as more sensitive than age: add it to `DATA_CLASSIFICATION.md`, and add a Terms and Privacy tick at sign-up at the same time.
8. **Default units.** Done: onboarding starts on lbs and ft/in for US, Liberia and Myanmar devices, kg and cm elsewhere.
