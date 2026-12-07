"""Fictional history v1. All times are authored UTC, including availability delays.

No text, values or identities are copied from a patient. This is a fixed chart
at morning handover. Histories are attributed statements and can disagree.
"""

# Date, visit reason, signed note, optional chemistry (creatinine, potassium, sodium).
VISITS = [
    ('2022-03-09', 'Diabetes review',
     'Lives with her partner. Walks to the shops and manages her own tablets. '
     'Type 2 diabetes and hypertension. Taking metformin and ramipril. '
     'Reports a childhood rash with penicillin. No further details today.', (91, 4.2, 140)),
    ('2022-11-16', 'Right knee pain',
     'Pain going downstairs since increasing her walking. No swelling or fall. '
     'Agreed to try physiotherapy. Prefers morning appointments.', None),
    ('2023-04-20', 'Kidney function review',
     'Persistent reduction in kidney function over the last year. Chronic kidney disease '
     'added to problem list. No oedema. Continues to garden most mornings.', (103, 4.6, 139)),
    ('2023-09-08', 'Dysuria',
     'Two days of frequency and burning without fever or flank pain. Urine sent. '
     'Will call with the result. Has transport home with her partner.', None),
    ('2023-09-12', 'Telephone follow-up',
     'Reached at home. Urinary symptoms have settled. Discussed the urine report. '
     'No ongoing fever or pain. Finished the prescribed course of cefalexin without rash.', None),
    ('2024-02-15', 'Annual review',
     'Knee much better after physiotherapy. Independent on stairs. Home blood pressure '
     'diary reviewed. Still using a weekly pill box. No urinary symptoms.', (108, 4.5, 138)),
    ('2024-10-03', 'Eye clinic',
     'New reading glasses arranged. Mild cataract changes. Review in twelve months. '
     'Attended alone. Uses the bus for appointments.', None),
    ('2025-02-11', 'Renal follow-up',
     'Weight stable and no ankle swelling. Taking ramipril 5 mg daily and metformin '
     '500 mg twice daily. No recent change to either prescription.', (110, 4.7, 140)),
    ('2025-06-05', 'Light-headedness on standing',
     'Several dizzy spells since the last visit. No syncope. Stop ramipril today. '
     'Patient will remove it from her pill box and bring home readings next visit. '
     'Continue metformin. Printed list supplied.', (112, 4.6, 139)),
]

# Signed time, title, author role, narrative. Notes only describe information
# available to that writer. The old list is deliberately reconciled later.
NOTES = [
    ('07:12', 'Triage', 'ED nurse',
     'Partner drove her in after a shaking chill before dawn. Burning on passing urine for two days. '
     'New right-sided back pain overnight. Vomited once. Alert and answering questions.'),
    ('07:44', 'Emergency assessment', 'ED registrar',
     'Usually independent. Passed very little urine since last night and has barely drunk today. '
     'No cough, breathlessness or diarrhoea. Right loin tender to percussion. Abdomen soft. '
     'Dry mouth, warm extremities, chest clear.\n\nOld printed list in her bag reads metformin '
     'and ramipril. Too nauseated to confirm tablets. Penicillin rash as a child by history. '
     'Concern for urinary infection with volume depletion. Blood and urine sent.'),
    ('08:18', 'Nursing progress', 'ED nurse',
     'IV access left forearm. Fluids running. Partner at bedside. Passed a small amount of dark urine. '
     'Still feels cold. Call bell in reach.'),
    ('09:40', 'Medical admission', 'Medical registrar',
     'Fever and flank pain with pyuria. Renal function worse than the June bloods. '
     'No respiratory focus on examination. Has had the first antibiotic dose. '
     'Await cultures and renal imaging. Hold metformin during acute illness. '
     'Check the home medicines with pharmacy before restarting any antihypertensive.'),
    ('11:25', 'Ward transfer', 'Ward nurse',
     'Walked from trolley to bed with one assisting. Normally walks unaided. '
     'Partner has taken handbag home to collect the current medication list. '
     'Small sips tolerated. No further vomiting.'),
    ('14:10', 'Medicines reconciliation', 'Ward pharmacist',
     'Spoke with the patient and her partner and checked the June GP letter. The list from ED predates '
     'that visit. She stopped ramipril in June because of dizziness. Her only regular tablet at home '
     'is metformin 500 mg twice daily, last taken yesterday evening. Occasional paracetamol. '
     'She recalls a rash in childhood but cannot describe it. Reports taking cefalexin in 2023 without difficulty.'),
    ('16:35', 'Afternoon review', 'Medical resident',
     'Sitting out of bed. Less flank pain. Ultrasound report reviewed. Repeat chemistry back. '
     'Still drinking less than usual. Partner updated with permission. No organism reported to the ward.'),
    ('21:20', 'Evening nursing note', 'Ward nurse',
     'Ate half of dinner. Mobilised to bathroom twice with supervision. No rigors this shift. '
     'Evening metformin withheld as discussed with medical team.'),
    ('+05:55', 'Night shift handover', 'Ward nurse',
     'Slept intermittently. Passed urine overnight. No oxygen required. Morning bloods collected. '
     'Would like her partner present when the team comes around.'),
    ('+06:48', 'Pre-round update', 'Medical resident',
     'Awake and drinking tea. Mild residual right loin discomfort. Repeat chemistry available. '
     'Blood and urine cultures still pending on review. No discharge decision yet.'),
]

# Time, Celsius, pulse, respirations, SpO2 on air, systolic, diastolic.
VITALS = [
    ('07:08', 39.1, 118, 23, 96, 98, 59), ('07:45', 39.0, 114, 22, 96, 99, 61),
    ('08:20', 38.7, 106, 21, 97, 107, 63), ('09:15', 38.3, 102, 20, 97, 111, 65),
    ('11:10', 37.9, 98, 20, 97, 114, 68), ('13:15', 37.7, 96, 19, 96, 116, 69),
    ('15:30', 38.1, 99, 19, 97, 112, 66), ('17:30', 37.8, 94, 18, 97, 118, 70),
    ('20:10', 37.5, 89, 18, 97, 121, 72), ('+00:15', 37.3, 85, 17, 96, 119, 68),
    ('+04:15', 37.1, 83, 17, 97, 122, 70), ('+06:35', 37.2, 84, 18, 97, 124, 72),
]

# Order time, drug, route, ordered dose, unit, instruction, events.
# A missing event is distinct from an explicit non-administration with a reason.
ORDERS = [
    ('07:25', 'Sodium chloride 0.9%', 'IV', 500, 'mL', 'Once',
     [('07:32', None)]),
    ('07:26', 'Paracetamol', 'oral', 1000, 'mg', 'As required for pain or fever',
     [('07:38', None), ('15:44', None)]),
    ('07:35', 'Ondansetron', 'IV', 4, 'mg', 'Once for nausea', [('07:42', None)]),
    ('07:49', 'Ceftriaxone', 'IV', 1000, 'mg', 'Every 24 hours', [('08:03', None)]),
    ('08:30', 'Sodium chloride 0.9%', 'IV', 500, 'mL', 'Once', [('08:42', None)]),
    ('08:45', 'Metformin', 'oral', 500, 'mg', 'Twice daily with meals',
     [('09:32', 'Withheld on medical review of renal function'),
      ('18:04', 'Medical hold continues')]),
    ('11:40', 'Heparin', 'subcutaneous', 5000, '[iU]', 'Every 8 hours',
     [('12:00', None), ('20:02', None), ('+04:05', None)]),
    ('12:05', 'Ondansetron', 'oral', 4, 'mg', 'As required for nausea', []),
]
