
# WARNING: THIS FILE IS AUTO-GENERATED. DO NOT MODIFY.

# This file was generated from chat.idl
# using RTI Code Generator (rtiddsgen) version 4.6.0.
# The rtiddsgen tool is part of the RTI Connext DDS distribution.
# For more information, type 'rtiddsgen -help' at a command shell
# or consult the Code Generator User's Manual.

from dataclasses import field
from typing import Union, Sequence, Optional
import rti.idl as idl
import rti.rpc as rpc
from enum import IntEnum
import sys
import os
from abc import ABC



@idl.struct(
    type_annotations = [idl.xtypes_compliance(0x0000018C), ],

    member_annotations = {
        'username': [idl.key, idl.bound(128),],
        'group': [idl.bound(128),],
        'firstName': [idl.bound(128),],
        'lastName': [idl.bound(128),],
    }
)
class ChatUser:
    username: str = ""
    group: str = ""
    firstName: Optional[str] = None
    lastName: Optional[str] = None

@idl.struct(
    type_annotations = [idl.xtypes_compliance(0x0000018C), ],

    member_annotations = {
        'fromUser': [idl.key, idl.bound(128),],
        'toUser': [idl.key, idl.bound(128),],
        'toGroup': [idl.key, idl.bound(128),],
        'message': [idl.bound(1024),],
    }
)
class ChatMessage:
    fromUser: str = ""
    toUser: str = ""
    toGroup: str = ""
    message: str = ""
