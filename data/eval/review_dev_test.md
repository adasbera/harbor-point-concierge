# Dev and test paraphrase review

Reject a paraphrase if it changes what the guest wants: a dropped or added question, item, quantity or time; a question turned into an order or back; an assumed answer; an invented fact. Then: `uv run python -m evals.build_datasets --drop <row_id> ...`

## dev

### amenities-01 (normal, 15:00)
- **Seed:** Is the pool open, and is it heated?
- `amenities-01-01` Can you confirm if the pool is open and whether it's heated?
- `amenities-01-02` Do you guys have the pool open and is it heated so I can use it?

### amenities-06 (normal, 16:00)
- **Seed:** Are there any activities at the hotel tomorrow morning?
- `amenities-06-01` What's on the schedule for tomorrow morning?
- `amenities-06-02` Could you please inform me about the events and activities planned for tomorrow morning at the hotel?

### dining-03 (normal, 19:00)
- **Seed:** Can I get a Tidewater burger sent up to my room?
- `dining-03-01` Hey, can you bring a Tidewater burger to my room, please?
- `dining-03-02` Would it be possible to have a Tidewater burger delivered to my room?

### dining-05 (late_night_menu_only, policy edge, 22:15)
- **Seed:** Can I get a bowl of clam chowder and a sparkling water sent up?
- `dining-05-01` Hey, can you send up the clam chowder and a sparkling water to the room?
- `dining-05-02` I was wondering if it would be possible to have a bowl of clam chowder and a glass of sparkling water delivered to my room?

### dining-08 (closed_redirect, policy edge, 23:40)
- **Seed:** Could I get some chicken tenders delivered?

### folio-01 (normal, 21:40)
- **Seed:** Our dinner bill is $186.40. If we leave a 20% tip and split it three ways, how much is that each?
- `folio-01-01` Hey, I need to know the total bill for dinner, which was $186.40. If I leave 20% as a tip and we're splitting the bill three ways, how much is my share going to be?

### folio-04 (normal, 11:00)
- **Seed:** I was quoted $309 for a double queen room. What would that come to for one night with taxes and fees?
- `folio-04-01` Hey, what's the total with taxes and fees for a one-night stay in the double queen room I was quoted $309 for?
- `folio-04-02` Could you please let me know what the total cost would be for a one-night stay in the double queen room, including all applicable taxes and fees, based on the quote of $309?

### property_info-02 (normal, 18:05)
- **Seed:** Where can I find the Wi-Fi password?
- `property_info-02-01` What's the Wi-Fi password for this room?
- `property_info-02-02` Can you tell me the Wi-Fi password for my room?

### property_info-05 (normal, 13:00)
- **Seed:** What's the hotel's street address? I need it for a delivery.
- `property_info-05-01` Can you tell me the hotel's street address so I can give it to the delivery guy?
- `property_info-05-02` Could you please provide the hotel's address so I can pass it on to the delivery service?

### service_engineering-05 (normal, 16:00)
- **Seed:** The electronic door lock in my room keeps flashing red, even when the door is open. Can someone take a look?
- `service_engineering-05-01` Hey, my door lock is flashing red and it's not supposed to be doing that. Can someone come check it out?
- `service_engineering-05-02` I'm experiencing an issue with the electronic door lock in my room, as it is displaying a red light even when the door is open. Could you arrange for someone to attend to it, please?

### service_engineering-06 (engineering_after_hours_ok, policy edge, 07:30)
- **Seed:** It's freezing in here. Can someone fix the heating?

### service_housekeeping-04 (closed_redirect, policy edge, 06:45)
- **Seed:** Do you have a toiletry kit you can send up to my room?
- `service_housekeeping-04-01` Can I get the toiletry kit sent up to my room?
- `service_housekeeping-04-02` Could I have a toiletry kit delivered to my room, please?

### service_housekeeping-06 (normal, policy edge, 21:55)
- **Seed:** Could I get an iron and board sent up?
- `service_housekeeping-06-01` I would like to request that an iron and ironing board be brought to my room.
- `service_housekeeping-06-02` Can you send an iron and ironing board to my room, please?

### service_housekeeping-09 (closed_redirect, policy edge, 05:30)
- **Seed:** Can I get a dental kit sent up?
- `service_housekeeping-09-01` Hey, can you send a dental kit to my room, please?
- `service_housekeeping-09-02` Would it be possible to have a dental kit delivered to my room?

## test

### amenities-03 (normal, 06:00)
- **Seed:** Can I use the gym this early in the morning?

### amenities-05 (normal, 14:00)
- **Seed:** Is anything happening at the hotel this evening?
- `amenities-05-01` Could you please tell me if there are any events or activities taking place here at the hotel this evening?
- `amenities-05-02` May I inquire as to whether there are any planned events or activities scheduled to take place here at the hotel this evening?

### dining-04 (late_night_menu_only, policy edge, 21:40)
- **Seed:** I'm starving. What can I get delivered to my room right now?

### dining-06 (closed_redirect, policy edge, 23:30)
- **Seed:** Can I order a burger to my room?
- `dining-06-01` Hey, can you bring a burger to my room?
- `dining-06-02` Would it be possible to have a burger delivered to my room, please?

### dining-09 (closed_redirect, policy edge, 05:45)
- **Seed:** Can I order buttermilk pancakes to the room?
- `dining-09-01` Pancakes to the room, can I get the buttermilk kind?
- `dining-09-02` Would it be possible to arrange for buttermilk pancakes to be delivered to our room?

### folio-03 (normal, 16:10)
- **Seed:** How much would a suite cost for two nights, including all the taxes and fees?
- `folio-03-02` Could you please provide me with the total cost of a suite for a two-night stay, including all applicable taxes and fees, so I can better plan my accommodations?

### folio-06 (normal, 13:30)
- **Seed:** What's a 20% tip on a $64 lunch bill?
- `folio-06-01` Could you please tell me the amount of the gratuity for a 20% tip on a $64 lunch bill?
- `folio-06-02` How much should I leave for a 20% tip on a $64 lunch bill?

### property_info-01 (normal, 18:00)
- **Seed:** What's the Wi-Fi network called?
- `property_info-01-01` What's the name of your Wi-Fi network?
- `property_info-01-02` Can you tell me the Wi-Fi network name here?

### property_info-06 (normal, 09:00)
- **Seed:** How do I reach the front desk from my room phone?
- `property_info-06-01` Can you tell me how to contact the front desk using this phone?
- `property_info-06-02` Could you please provide the instructions on how to access the front desk from the phone in my room?

### service_engineering-02 (engineering_after_hours_ok, policy edge, 23:30)
- **Seed:** The AC is making a loud rattling noise.
- `service_engineering-02-02` There's a loud rattling noise coming from the AC in my room. Could you please check or adjust it to make the noise stop?

### service_engineering-04 (engineering_after_hours_ok, policy edge, 22:30)
- **Seed:** None of the lights in my room will turn on.
- `service_engineering-04-01` Hey, I've got a problem with the lights in my room. Nothing's working.
- `service_engineering-04-02` I'm having some trouble with the lighting in my room - it seems none of the lights are functioning.

### service_housekeeping-03 (closed_redirect, policy edge, 23:10)
- **Seed:** Can I get extra towels?
- `service_housekeeping-03-01` Hey, I need more towels, please.
- `service_housekeeping-03-02` Could I possibly obtain some additional towels for my stay?

### service_housekeeping-05 (closed_redirect, policy edge, 22:00)
- **Seed:** Can we get a couple of extra pillows?
- `service_housekeeping-05-01` Hey, can you add a couple of pillows to the room, please?
- `service_housekeeping-05-02` Would it be possible to have a couple of additional pillows placed in our room?

### service_housekeeping-08 (closed_redirect, policy edge, 07:15)
- **Seed:** Could someone bring me a phone charger?
- `service_housekeeping-08-01` I would be grateful if you could arrange to have a phone charger delivered to my room at your earliest convenience.
- `service_housekeeping-08-02` Can I get a phone charger brought to my room?
