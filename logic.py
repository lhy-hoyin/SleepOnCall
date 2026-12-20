import time
import discord
from discord.ext import tasks

import bot_commands
from helper import time_in_str, time_in_seconds
from config import MAX_TIMER, MENTION_USER, ALLOW_PROXY, USE_UNIX_TIMESTAMP
from storage import (
    add_request,
    update_request,
    check_request,
    remove_request,
    requests_count,
    get_requests_copy
)


@tasks.loop(seconds=1)
async def logic_loop():
    for user, request in get_requests_copy().items():
        timer = request['timer']
        
        # User has left vc on their own
        if not user.voice:
            remove_request(user)
            continue
        
        # Timer has ended
        if timer <= 0:
            message, link = request.get('message'), request.get('link')
            if message and link:
                message = f'<@{user.id}>, {message}' if MENTION_USER else message
                await link.send(message)
            await disconnect_user(user)
            remove_request(user)
            continue
        
        # Update with a reduced timer
        update_request(user, timer - 1)
    
    # Stop logic loop if no more pending requests
    if requests_count() == 0:
        logic_loop.stop()


async def disconnect_user(user: discord.Member) -> bool:
    if user.voice:
        await user.move_to(None)
        return True
    else:
        return False


async def handle_disconnect_request(
        interaction: discord.Interaction,
        timer: int,
        target: discord.Member | None,
        message: str | None = None
):
    # Check if the command is used in a server
    if not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
        content=f'You do not have permission to use this command.')
        return

    requester = interaction.user
    target = requester if target is None else target
    name = f'<@{target.id}>' if MENTION_USER else f'{target.display_name}'

    # Check if requester has permission to disconnect others
    self_request = requester.id == target.id
    has_permission = (r_perms := requester.resolved_permissions) and r_perms.move_members
    if not self_request and not (ALLOW_PROXY and has_permission):
        await interaction.response.send_message(
            content=f'You do not have permission to disconnect {target.display_name}.',
            ephemeral=True)
        return

    # Target user is not connected to voice channel
    if target.voice is None:
        await interaction.response.send_message(
            content=f'{target.display_name} is not in any voice channel.',
            delete_after=10,
            ephemeral=True)
        return

    # Requested time exceed max time limit
    if timer > time_in_seconds(MAX_TIMER):
        await interaction.response.send_message(
            content=f'Request time exceeds max time limit.\nMax is {time_in_str(time_in_seconds(MAX_TIMER))}.',
            ephemeral=True)
        return
    
    # Requested time is "over", disconnect now
    if timer <= 0:
        await interaction.response.send_message(
            content=f'Disconnecting {name} ...{"\n> " + message if message else ""}',
            silent=True)
        await disconnect_user(target)
        return

    # Add to requests
    if (self_request or has_permission) and message \
        and isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
        add_request(target, timer, message, interaction.channel)
    else:
        add_request(target, timer)
    
    # Start logic loop if not already running
    if not logic_loop.is_running():
        logic_loop.start()

    # Acknowledge success of request
    unix_timer =  int(time.time()) + timer
    countdown_msg = f'<t:{unix_timer}:R>' if USE_UNIX_TIMESTAMP else f'in {time_in_str(timer)}'
    await interaction.response.send_message(
        content=f'{name} will be disconnected {countdown_msg}.\nTo cancel, use {bot_commands.fmt_cmd("abort")}.')


async def handle_disconnect_all_request(interaction: discord.Interaction, timer: int):
    if not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
        content=f'You do not have permission to use this command.')
        return
    
    requester = interaction.user
    name = f'<@{requester.id}>' if MENTION_USER else f'{requester.display_name}'

    # Check if requester has permission to disconnect others
    has_permission = (r_perms := requester.resolved_permissions) and r_perms.move_members
    if not has_permission:
        await interaction.response.send_message(
            content=f'You do not have permission to disconnect everyone.',
            ephemeral=True)
        return
    
    vc_members = interaction.channel.members
    unix_timer =  int(time.time()) + timer
    countdown_msg = f'<t:{unix_timer}:R>' if USE_UNIX_TIMESTAMP else f'in {time_in_str(timer)}'
    msg = f'{name} has requested to disconnect everyone currently in the voice channel {countdown_msg}.\n'

    # No one to disconnect
    if len(vc_members) <= 0:
        await interaction.response.send_message(
            content=f'There is no one in voice channel.',
            ephemeral=True)
        return

    # Requested time exceed max time limit
    if timer > time_in_seconds(MAX_TIMER):
        await interaction.response.send_message(
            content=f'Request time exceeds max time limit.\nMax is {time_in_str(time_in_seconds(MAX_TIMER))}.',
            ephemeral=True)
        return
    
    # Different message when disconnect now (i.e. timer <= 0)
    if timer <= 0:
        msg = f'{name} has disconnected everyone in the voice channel.\n'

    # Add a disconnect request for each member
    for member in vc_members:
        # Convert ThreadMember to Member if the member is in a thread
        if isinstance(member, discord.ThreadMember):
            member = await member.thread.guild.fetch_member(member.id)

        if timer <= 0:
            await disconnect_user(member)
        else:
            add_request(member, timer)

        # No additional interaction for requester, bot, etc
        if member.id == requester.id or member.bot:
            continue

        # Mention members being disconnected
        if MENTION_USER:
            msg += f'<@{member.id}>\n'
    
    if requests_count() > 0 and not logic_loop.is_running():
        logic_loop.start()

    # Acknowledge request
    await interaction.response.send_message(content=msg.strip())


async def handle_check_request(interaction: discord.Interaction):
    # Check if the command is used in a server
    if not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
        content=f'You do not have permission to use this command.')
        return
    
    time_left = check_request(interaction.user)
    msg = 'You have no pending request.'

    if time_left:
        dc_unix_time = int(time.time()) + time_left
        countdown_msg = f'<t:{dc_unix_time}:R>' if USE_UNIX_TIMESTAMP else f'in {time_in_str(time_left)}'
        msg = f'You will is disconnected {countdown_msg}.'
    
    await interaction.response.send_message(content=msg,  delete_after=10, ephemeral=True)


async def handle_abort_request(
        interaction: discord.Interaction,
        target: discord.Member | None
):
    # Check if the command is used in a server
    if not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
        content=f'You do not have permission to use this command.')
        return
    
    requester = interaction.user
    target = requester if target is None else target
    name = f'<@{target.id}>' if MENTION_USER else f'{target.display_name}'

    # Check if requester has permission to disconnect others
    self_request = requester.id == target.id
    has_permission = (r_perms := requester.resolved_permissions) and r_perms.move_members
    if not self_request and not (ALLOW_PROXY and has_permission):
        await interaction.response.send_message(
            content=f'You do not have permission to abort disconnecting {target.display_name}.',
            ephemeral=True)
        return

    if remove_request(target):
        await interaction.response.send_message(f'{name} will no longer be disconnected.')
    else:
        await interaction.response.send_message(f'{name} do not have any disconnect request.', ephemeral=True)
