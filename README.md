# Instagram Client Agent

Replies to your Instagram DMs and comments in a soft, human tone, quotes prices from your own list, collects custom-order details, and hands over to you for payment and special cases. You chat with clients from a simple inbox page.

## How it works

1. A client DMs or comments on your page.
2. Instagram notifies this app.
3. Claude replies using only what you wrote in `products.yaml`.
4. If it's about payment, a complaint, a discount, or something it doesn't know, the chat is marked **Needs you** in your inbox.
5. When you reply from the inbox, the agent pauses for that client. Press **Resume agent** to turn it back on.

## Step 1: Fill in your permanent details

Open `products.yaml` and replace the examples with your business description, delivery time, shipping note, offers rules and payment instructions. Prices, fabric and colors are NOT kept here because they change with every reel. Those go on the Inventory page (see "Your daily routine" below). The agent never quotes anything that isn't in the file or in your inventory.

## Step 2: Get your keys

1. **Claude API key:** create one at console.anthropic.com and put it in `.env` as `ANTHROPIC_API_KEY`.
2. **Instagram:** your account must be a Business or Creator account.
   - Create an app at developers.facebook.com and add the **Instagram API (Unified Login)** product.
   - Add your Instagram account, generate an access token, and copy it to `IG_ACCESS_TOKEN`.
   - Copy the app secret to `IG_APP_SECRET`.
   - Request permissions for messages and comments (`instagram_business_manage_messages` and `instagram_business_manage_comments`). While your app is in development mode it only works for accounts added as testers. To reply to the public, submit the app for Meta's review.
3. Copy `.env.example` to `.env` and fill in every line, including a dashboard password.

## Step 3: Put it online

The app must be reachable from the internet so Instagram can reach it. The easiest route is a small cloud service such as Railway, Render, or a basic VPS.

- Start command: `uvicorn main:app --host 0.0.0.0 --port 8000`
- Install command: `pip install -r requirements.txt`
- Add your `.env` values as environment variables.
- Use a persistent disk/volume so `data.db` (your chat history) is kept.

## Step 4: Connect the webhook

In your Meta app's webhook settings:

- Callback URL: `https://YOUR-SITE/webhook`
- Verify token: the same word as `IG_VERIFY_TOKEN`
- Subscribe to **messages** and **comments**.

## Step 5: Use it

Open `https://YOUR-SITE/` and log in with username `owner` and your dashboard password. Check it a few times a day for chats marked **Needs you**.

## Your daily routine (about 1-2 minutes per reel)

1. Post your reel as usual. You don't need to put any price in the reel or caption.
2. Open your dashboard on your phone, tap **Inventory**, then **+ Add**.
3. Enter the product name, a keyword from the reel caption, the fabric, the price, any story or details, and the colors (separate with commas). The price note defaults to "excluding shipping charges".
4. As stock sells out, tap a color on the Inventory page to switch it to **sold out** (strikethrough). Tap again to make it available. The agent changes immediately. In **Edit** you can add a note to a color, like "only 2 left", add new colors, or change the price.
5. When a product is finished, tap **Remove**. The agent stops offering it.

How the agent uses it:
- It tells clients which colors are available and gives the price together with "excluding shipping charges".
- If a client asks for a sold-out color, it says so kindly and suggests the available ones.
- Prices, fabric and stock are sent **only in DMs**. On a public comment it replies with a short line and sends the details privately.
- For a comment on a reel, it reads the reel's caption and matches it to your product using the name or keyword. If it can't tell which design, it asks the client.
- Only your 30 most recent active products are shown to the agent, which keeps costs low. Remove old ones.

## Features that save time and money

- **Free quick replies:** simple messages like "hi", "price", "delivery" are answered instantly from the `quick_replies` section of `products.yaml`, without using the AI. They are used only for short messages when the client has no order in progress. Greetings and "price" are used only for a client's first message, and none of them quote a price. Edit them to match your details.
- **Follow-up nudge:** if a client goes quiet for 4+ hours (and it's still inside Instagram's 24-hour window), the agent sends ONE gentle follow-up, only between 9am and 9pm India time. Change the wording with `follow_up_message` in `products.yaml`, or leave it empty to turn it off.
- **Inbox summary:** the top of your inbox shows how many chats need you, how many orders are open, and how many replies the agent sent today.
- **Lower AI cost:** the price list is cached so repeat replies cost less. To go cheaper still, set `CLAUDE_MODEL=claude-haiku-5-5` in `.env` (simpler and cheaper; check a few replies to be sure you like the tone).

## Good to know

- Instagram only lets you message a client within 24 hours of their last message. Comment-to-DM replies are allowed within 7 days of the comment.
- Test with a friend's account first and read the replies before you go live.
- Images, voice notes, and stickers are passed to you as "needs attention"; the agent can't view them yet.
- Never let the agent confirm a payment. Check your bank or UPI yourself, then reply from the inbox.
- Meta requires that people can reach a human. The inbox handover covers this.

## Files

- `products.yaml`: permanent business details, quick replies, and rules (edit rarely)
- Inventory page (in the dashboard): daily products, prices, fabric, colors, sold out
- `agent.py`: how Claude is instructed to talk and sell
- `main.py`: webhook and inbox
- `instagram.py`: sending messages and comment replies
- `db.py`: chat storage
