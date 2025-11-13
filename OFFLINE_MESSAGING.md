# Offline Messaging Feature

## Overview
This chat application now supports offline messaging. When a user sends a direct message to an offline user, the message is automatically queued and delivered when the recipient reconnects.

## How It Works

### Message Queueing
- When sending a **direct message** to an offline user, the message is automatically stored in a queue
- Group messages are always sent immediately (not queued)
- The queue is persisted to disk in `.offline_queue_{username}.json` files

### Message Delivery
- When a user comes online, all queued messages for that user are automatically delivered
- Messages are delivered in the order they were received
- The queue is cleared after successful delivery

### Implementation Details

**Key Components:**
1. **Online User Tracking**: Maintains a set of currently online users
2. **Message Queue**: Stores messages per recipient using a `defaultdict(list)`
3. **Persistent Storage**: Queue is saved to/loaded from JSON files
4. **Automatic Delivery**: Messages delivered when users join (in `_user_monitor`)

**Modified Files:**
- `dds_app.py`: Added offline messaging logic with minimal changes

**New Methods:**
- `_load_offline_queue()`: Loads queued messages on startup
- `_save_offline_queue()`: Persists queue to disk
- `_initialize_online_users()`: Initializes online user tracking
- `_queue_message()`: Adds message to queue for offline user
- `_deliver_queued_messages()`: Sends queued messages when user comes online

## Usage

No changes to the user interface are required. The offline messaging feature works automatically:

1. **Sending to Offline User**: 
   - Select an offline user from the online users list
   - Type your message and send
   - Message will be queued (logged in console)

2. **Receiving Queued Messages**:
   - When you reconnect, any queued messages are delivered automatically
   - Messages appear in your chat window as normal

## Technical Notes

- Queue files are named `.offline_queue_{username}.json`
- Messages are stored as JSON dictionaries with fields: `fromUser`, `toUser`, `toGroup`, `message`
- Online status is determined by DDS presence (ALIVE/NOT_ALIVE instance states)
- The implementation uses minimal code changes for maximum compatibility
