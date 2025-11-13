# dds_app.py
# RTI Connext DDS Python chat app runtime (group chat + cross-group DMs)
# - Group messages are published on partition:  group/<groupName>
# - Direct messages are published on partition: user/<recipientUsername>
# - Subscriber listens on both: group/<myGroup> AND user/<myUsername>
# - ContentFilteredTopic: (toUser == me) OR (toGroup == myGroup)
#
# IMPORTANT:
# - Use TRANSIENT_LOCAL durability + KEEP_LAST depth in chat_qos.xml for ChatMessage_Profile.
# - In monitors, always TAKE (not READ) with NOT_READ state to avoid infinite triggering.

import os
import threading
import logging
import json
from typing import Callable, List
from collections import defaultdict

import rti.connextdds as dds
from chat import ChatUser, ChatMessage


class Handlers:
    """Callbacks for the host app to react to DDS events."""
    users_joined: Callable[[List[ChatUser]], None] = \
        lambda *_: logging.warning("users_joined handler not implemented")
    users_dropped: Callable[[List[ChatUser]], None] = \
        lambda *_: logging.warning("users_dropped handler not implemented")
    message_received: Callable[[List[ChatMessage]], None] = \
        lambda *_: logging.warning("message_received handler not implemented")


class DDSApp:
    """Wires RTI DDS entities for the Chat app."""

    # ---- Topics & QoS profile names (keep in sync with chat_qos.xml) ----
    TOPIC_NAME_USER = "ChatUser"
    TOPIC_NAME_MESSAGE = "ChatMessage"

    # QoS provider (XML file) and profiles
    QOS_PROVIDER_XML = os.environ.get("CHAT_QOS_XML", "chat_qos.xml")
    QOS_PROFILE_PARTICIPANT = "Chat_Library::Chat_Profile"
    QOS_PROFILE_USER = "Chat_Library::ChatUser_Profile"
    QOS_PROFILE_MSG = "Chat_Library::ChatMessage_Profile"

    def __init__(self, user: ChatUser, handlers: Handlers = Handlers(),
                 auto_join: bool = True, domain_id: int = 0):
        """
        :param user: current user sample (username, group, names).
        :param handlers: callbacks to UI/app.
        :param auto_join: if True, immediately write the user presence.
        :param domain_id: DDS domain id.
        """
        self.user = user
        self.handlers = handlers

        # ---- Offline message queue ----
        self.offline_queue_file = f".offline_queue_{user.username}.json"
        self.offline_queue = defaultdict(list)  # {username: [messages]}
        self.online_users = set()  # Track online users
        self._load_offline_queue()

        # ---- Participant / QoS ----
        self.participant = dds.DomainParticipant(domain_id)
        self.qos = dds.QosProvider(self.QOS_PROVIDER_XML)

        # ---- Stop condition (to cleanly exit threads) ----
        self.stop_condition = dds.GuardCondition()

        # ==========================
        #  USER PRESENCE (ChatUser)
        # ==========================
        self.topic_user = dds.Topic(self.participant, self.TOPIC_NAME_USER, ChatUser)

        self.writer_user = dds.DataWriter(
            self.topic_user,
            qos=self.qos.datawriter_qos_from_profile(self.QOS_PROFILE_USER)
        )
        self.reader_user = dds.DataReader(
            self.topic_user,
            qos=self.qos.datareader_qos_from_profile(self.QOS_PROFILE_USER)
        )

        # Monitor joins/leaves (ALIVE/NOT_ALIVE)
        self.user_not_read_alive = dds.DataState(
            dds.SampleState.NOT_READ, dds.ViewState.ANY, dds.InstanceState.ALIVE
        )
        self.user_not_alive_mask = dds.InstanceState.NOT_ALIVE_MASK

        self.reacdcond_user = dds.ReadCondition(self.reader_user, self.user_not_read_alive)

        self.waitset_user = dds.WaitSet()
        self.waitset_user.attach_condition(self.stop_condition)
        self.waitset_user.attach_condition(self.reacdcond_user)
        self.thread_user = threading.Thread(target=self._user_monitor, daemon=True)
        self.thread_user.start()

        # ==========================
        #  MESSAGES (ChatMessage)
        # ==========================
        self.topic_message = dds.Topic(self.participant, self.TOPIC_NAME_MESSAGE, ChatMessage)

        # Publishers:
        #   - pub_group: fixed partition "group/<group>"
        #   - pub_direct: we set partition to "user/<dest>" per-send for DMs
        self.pub_group = dds.Publisher(self.participant)
        self._set_partitions(self.pub_group, [f"group/{self.user.group}"])
        self.writer_message_group = dds.DataWriter(
            self.pub_group,
            self.topic_message,
            qos=self.qos.datawriter_qos_from_profile(self.QOS_PROFILE_MSG)
        )

        self.pub_direct = dds.Publisher(self.participant)  # partition set on send()
        self.writer_message_direct = dds.DataWriter(
            self.pub_direct,
            self.topic_message,
            qos=self.qos.datawriter_qos_from_profile(self.QOS_PROFILE_MSG)
        )

        # Subscriber listens to BOTH:
        #   - current group: group/<group>
        #   - my personal DM channel: user/<myUsername>
        self.sub_msg = dds.Subscriber(self.participant)
        self._set_partitions(self.sub_msg, [f"group/{self.user.group}", f"user/{self.user.username}"])

        # Keep original filter (username OR group)
        filter_expression = "toUser = %0 OR toGroup = %1"
        filter_parameters = [f"'{self.user.username}'", f"'{self.user.group}'"]
        self.reader_cft = dds.ContentFilteredTopic(
            self.topic_message,
            "filterByUsernameOrGroup",
            dds.Filter(filter_expression, filter_parameters)
        )
        self.reader_message = dds.DataReader(
            self.sub_msg,
            self.reader_cft,
            qos=self.qos.datareader_qos_from_profile(self.QOS_PROFILE_MSG)
        )

        # IMPORTANT: ReadCondition must be NOT_READ to avoid infinite wakeups
        self.msg_not_read_any = dds.DataState(
            dds.SampleState.NOT_READ, dds.ViewState.ANY, dds.InstanceState.ANY
        )
        self.readcond_msg = dds.ReadCondition(self.reader_message, self.msg_not_read_any)

        self.waitset_msg = dds.WaitSet()
        self.waitset_msg.attach_condition(self.stop_condition)
        self.waitset_msg.attach_condition(self.readcond_msg)
        self.thread_msg = threading.Thread(target=self._message_monitor, daemon=True)
        self.thread_msg.start()

        if auto_join:
            self.user_join()
            # Initialize online users list with currently connected users
            self._initialize_online_users()

    # ---------------------------
    #  Public API used by app.py
    # ---------------------------

    def user_join(self):
        """Announce my presence."""
        try:
            self.writer_user.write(self.user)
        except Exception as ex:
            logging.exception("Failed to write user presence: %s", ex)

    def user_update_group(self, group: str):
        """Change my group (updates partitions and filter)."""
        self.user.group = group

        # Update group publisher and subscriber partitions
        self._set_partitions(self.pub_group, [f"group/{group}"])
        self._set_partitions(self.sub_msg, [f"group/{group}", f"user/{self.user.username}"])

        # Update the CFT parameter for group
        self.reader_cft.filter_parameters = [f"'{self.user.username}'", f"'{group}'"]

        # Re-announce presence
        self.user_join()

    def user_leave(self):
        """Dispose my presence and stop threads (optional to call on GUI exit)."""
        try:
            self.writer_user.dispose(self.user)
        except Exception:
            # ignore if not registered
            pass
        self._save_offline_queue()  # Save queue before leaving
        self.stop_condition.trigger_value = True  # stop both monitors

    def user_list(self) -> List[ChatUser]:
        """Return current active user samples (simple read)."""
        try:
            # Return ALIVE samples; use READ (non-destructive) is fine here
            state = dds.DataState(dds.SampleState.ANY, dds.ViewState.ANY, dds.InstanceState.ALIVE)
            samples = self.reader_user.select().state(state).read_data()
            return list(samples)
        except Exception as ex:
            logging.exception("user_list failed: %s", ex)
            return []

    def message_send(self, destination: str, message: str):
        """
        Send a message.
        destination:
          - If equals my current group or empty → group message (group/<group>)
          - Else → direct message to username (user/<username>)
        """
        if destination is None:
            destination = ""

        sample = ChatMessage(fromUser=self.user.username,
                             toUser=destination,
                             toGroup=destination,
                             message=message)

        try:
            if destination == self.user.group or destination.strip() == "":
                # Group chat - always send immediately
                self.writer_message_group.write(sample)
            else:
                # Direct message - check if user is online
                if destination in self.online_users:
                    # User is online, send immediately
                    self._set_partitions(self.pub_direct, [f"user/{destination}"])
                    self.writer_message_direct.write(sample)
                else:
                    # User is offline, queue the message
                    self._queue_message(destination, sample)
                    logging.info(f"Message queued for offline user: {destination}")
        except Exception as ex:
            logging.exception("Failed to send message: %s", ex)

    # ---------------------------
    #  Internal helpers
    # ---------------------------

    def _load_offline_queue(self):
        """Load offline message queue from file."""
        try:
            if os.path.exists(self.offline_queue_file):
                with open(self.offline_queue_file, 'r') as f:
                    data = json.load(f)
                    self.offline_queue = defaultdict(list, data)
                logging.info(f"Loaded {sum(len(msgs) for msgs in self.offline_queue.values())} queued messages")
        except Exception as ex:
            logging.exception(f"Failed to load offline queue: {ex}")

    def _save_offline_queue(self):
        """Save offline message queue to file."""
        try:
            with open(self.offline_queue_file, 'w') as f:
                json.dump(dict(self.offline_queue), f)
        except Exception as ex:
            logging.exception(f"Failed to save offline queue: {ex}")

    def _initialize_online_users(self):
        """Initialize the online users set with currently connected users."""
        try:
            users = self.user_list()
            for user in users:
                self.online_users.add(user.username)
            logging.info(f"Initialized online users: {self.online_users}")
        except Exception as ex:
            logging.exception(f"Failed to initialize online users: {ex}")

    def _queue_message(self, destination: str, message: ChatMessage):
        """Queue a message for an offline user."""
        msg_dict = {
            'fromUser': message.fromUser,
            'toUser': message.toUser,
            'toGroup': message.toGroup,
            'message': message.message
        }
        self.offline_queue[destination].append(msg_dict)
        self._save_offline_queue()

    def _deliver_queued_messages(self, username: str):
        """Deliver all queued messages to a user who just came online."""
        if username in self.offline_queue and self.offline_queue[username]:
            messages = self.offline_queue[username]
            logging.info(f"Delivering {len(messages)} queued messages to {username}")
            
            for msg_dict in messages:
                try:
                    sample = ChatMessage(
                        fromUser=msg_dict['fromUser'],
                        toUser=msg_dict['toUser'],
                        toGroup=msg_dict['toGroup'],
                        message=msg_dict['message']
                    )
                    self._set_partitions(self.pub_direct, [f"user/{username}"])
                    self.writer_message_direct.write(sample)
                except Exception as ex:
                    logging.exception(f"Failed to deliver queued message: {ex}")
            
            # Clear the queue for this user
            del self.offline_queue[username]
            self._save_offline_queue()

    @staticmethod
    def _set_partitions(pub_or_sub, names):
        """Set partition names on a Publisher or Subscriber."""
        if isinstance(names, str):
            names = [names]
        qos = pub_or_sub.qos
        qos.partition.name = names
        pub_or_sub.qos = qos

    # ---------------------------
    #  Monitor threads
    # ---------------------------

    def _user_monitor(self):
        """Watches ChatUser for joins/leaves and invokes handlers."""
        try:
            while True:
                active = self.waitset_user.wait(dds.Duration.from_seconds(1))
                for cond in active:
                    if cond == self.stop_condition:
                        return
                    if cond == self.reacdcond_user:
                        # TAKE all NOT_READ ALIVE to clear the condition
                        joined = self.reader_user.select().state(self.user_not_read_alive).take_data()
                        if joined:
                            try:
                                # Update online users list and deliver queued messages
                                for user_sample in joined:
                                    self.online_users.add(user_sample.username)
                                    # Deliver any queued messages for this user
                                    self._deliver_queued_messages(user_sample.username)
                                self.handlers.users_joined(joined)
                            except Exception:
                                logging.exception("users_joined handler error")
                        # TAKE any NOT_ALIVE to clear those as well
                        dropped = self.reader_user.select().state(self.user_not_alive_mask).take_data()
                        if dropped:
                            try:
                                # Remove from online users list
                                for user_sample in dropped:
                                    self.online_users.discard(user_sample.username)
                                self.handlers.users_dropped(dropped)
                            except Exception:
                                logging.exception("users_dropped handler error")
        except Exception as ex:
            logging.exception("User monitor crashed: %s", ex)

    def _message_monitor(self):
        """Watches ChatMessage and forwards samples to the handler."""
        try:
            while True:
                active = self.waitset_msg.wait(dds.Duration.from_seconds(1))
                for cond in active:
                    if cond == self.stop_condition:
                        return
                    if cond == self.readcond_msg:
                        # TAKE (destructive) to clear NOT_READ samples, so the condition resets
                        samples = self.reader_message.select().state(self.msg_not_read_any).take_data()
                        if samples:
                            try:
                                self.handlers.message_received(samples)
                            except Exception:
                                logging.exception("message_received handler error")
        except Exception as ex:
            logging.exception("Message monitor crashed: %s", ex)
