/**
 * M&M Live Dashboard
 * Displays chat, market, guild, and combat data from game memory capture
 */

(function() {
  'use strict';

  // State
  let chatData = [];
  let filteredChat = [];
  let currentChannel = '';
  let searchQuery = '';
  let playerFilter = '';
  let autoRefreshInterval = null;

  // DOM Elements
  const els = {
    // Status
    dataSource: document.getElementById('data-source'),
    msgCount: document.getElementById('msg-count'),
    lastUpdate: document.getElementById('last-update'),
    refreshBtn: document.getElementById('refresh-data'),
    autoRefresh: document.getElementById('auto-refresh'),

    // Tabs
    tabs: document.querySelectorAll('.dash-tab'),
    panels: document.querySelectorAll('.dash-panel'),

    // Chat
    chatSearch: document.getElementById('chat-search'),
    chatChannelFilter: document.getElementById('chat-channel-filter'),
    chatPlayerFilter: document.getElementById('chat-player-filter'),
    chatFeed: document.getElementById('chat-feed'),
    channelStats: document.getElementById('channel-stats'),
    exportChat: document.getElementById('export-chat'),

    // Market
    marketSearch: document.getElementById('market-search'),
    marketType: document.getElementById('market-type'),
    wtsCount: document.getElementById('wts-count'),
    wtbCount: document.getElementById('wtb-count'),
    uniqueItems: document.getElementById('unique-items'),
    activeSellers: document.getElementById('active-sellers'),
    listingsBody: document.getElementById('listings-body'),
    popularItems: document.getElementById('popular-items'),

    // Guild
    guildEventFilter: document.getElementById('guild-event-filter'),
    totalLevelups: document.getElementById('total-levelups'),
    totalPromotions: document.getElementById('total-promotions'),
    totalJoins: document.getElementById('total-joins'),
    totalLeaves: document.getElementById('total-leaves'),
    guildTimeline: document.getElementById('guild-timeline'),
    levelupLeaders: document.getElementById('levelup-leaders'),
    guildEventsBody: document.getElementById('guild-events-body'),

    // Combat
    combatTypeFilter: document.getElementById('combat-type-filter'),
    totalDamage: document.getElementById('total-damage'),
    totalHealing: document.getElementById('total-healing'),
    combatEvents: document.getElementById('combat-events'),
    totalDeaths: document.getElementById('total-deaths'),
    combatLog: document.getElementById('combat-log'),
    damageBreakdown: document.getElementById('damage-breakdown'),
  };

  // Initialize
  function init() {
    setupTabs();
    setupEventListeners();
    loadData();
  }

  // Tab navigation
  function setupTabs() {
    els.tabs.forEach(tab => {
      tab.addEventListener('click', () => {
        const panelId = tab.dataset.panel;
        els.tabs.forEach(t => t.classList.remove('active'));
        els.panels.forEach(p => p.classList.remove('active'));
        tab.classList.add('active');
        document.getElementById(`panel-${panelId}`).classList.add('active');
      });
    });
  }

  // Event listeners
  function setupEventListeners() {
    els.refreshBtn.addEventListener('click', loadData);
    els.autoRefresh.addEventListener('change', toggleAutoRefresh);
    els.chatSearch.addEventListener('input', debounce(filterChat, 200));
    els.chatChannelFilter.addEventListener('change', filterChat);
    els.chatPlayerFilter.addEventListener('input', debounce(filterChat, 200));
    els.exportChat.addEventListener('click', exportChatData);
    els.marketSearch.addEventListener('input', debounce(filterMarket, 200));
    els.marketType.addEventListener('change', filterMarket);
    els.guildEventFilter.addEventListener('change', filterGuild);
    els.combatTypeFilter.addEventListener('change', filterCombat);
  }

  // Auto-refresh toggle
  function toggleAutoRefresh() {
    if (els.autoRefresh.checked) {
      // Start polling every 30 seconds
      autoRefreshInterval = setInterval(loadData, 30000);
      els.dataSource.textContent += ' (auto)';
    } else {
      // Stop polling
      clearInterval(autoRefreshInterval);
      autoRefreshInterval = null;
    }
  }

  // Load data from file or API
  async function loadData() {
    els.dataSource.textContent = 'Loading...';

    try {
      // Always try fetching fresh data first (cache bust with timestamp)
      const response = await fetch('../../data/client/chat_snapshot.json?t=' + Date.now());
      if (response.ok) {
        const data = await response.json();
        chatData = data.messages || [];
        els.dataSource.textContent = 'Live data';
      } else if (typeof LIVE_DATA !== 'undefined') {
        // Fall back to bundled data
        chatData = LIVE_DATA.messages || [];
        els.dataSource.textContent = 'Bundled data';
      } else {
        throw new Error('No data available');
      }

      els.msgCount.textContent = chatData.length.toLocaleString();
      els.lastUpdate.textContent = new Date().toLocaleTimeString();

      renderAll();
    } catch (err) {
      console.error('Failed to load data:', err);
      els.dataSource.textContent = 'No data';
      els.chatFeed.innerHTML = `
        <div class="chat-empty">
          Failed to load chat data. Run:<br>
          <code>python mnm_client_db.py --chat-capture</code><br>
          Then refresh this page.
        </div>
      `;
    }
  }

  // Render all panels
  function renderAll() {
    filterChat();
    renderChannelStats();
    renderMarket();
    renderGuild();
    renderCombat();
  }

  // Chat Panel
  function filterChat() {
    currentChannel = els.chatChannelFilter.value;
    searchQuery = els.chatSearch.value.toLowerCase();
    playerFilter = els.chatPlayerFilter.value.toLowerCase();

    filteredChat = chatData.filter(msg => {
      if (currentChannel && msg.channel !== currentChannel) return false;
      if (searchQuery && !msg.text.toLowerCase().includes(searchQuery)) return false;
      // Player filter - matches at word boundary (start of message or after space)
      if (playerFilter) {
        const text = msg.text.toLowerCase();
        const pattern = new RegExp('(?:^|\\s)' + playerFilter.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
        if (!pattern.test(text)) return false;
      }
      return true;
    });

    // Sort newest first
    filteredChat.sort((a, b) => {
      if (!a.timestamp || !b.timestamp) return 0;
      return new Date(b.timestamp) - new Date(a.timestamp);
    });

    renderChatFeed();
  }

  function renderChatFeed() {
    if (filteredChat.length === 0) {
      els.chatFeed.innerHTML = '<div class="chat-empty">No messages match your filters.</div>';
      return;
    }

    const html = filteredChat.slice(0, 200).map(msg => `
      <div class="chat-message">
        <span class="chat-channel ${msg.channel}">${msg.channel}</span>
        <span class="chat-text">${escapeHtml(msg.text)}</span>
        <span class="chat-time">${formatTime(msg.timestamp)}</span>
      </div>
    `).join('');

    els.chatFeed.innerHTML = html;
  }

  function renderChannelStats() {
    const counts = {};
    chatData.forEach(msg => {
      counts[msg.channel] = (counts[msg.channel] || 0) + 1;
    });

    const sorted = Object.entries(counts).sort((a, b) => b[1] - a[1]);

    els.channelStats.innerHTML = sorted.map(([channel, count]) => `
      <div class="channel-badge ${channel}" onclick="document.getElementById('chat-channel-filter').value='${channel}'; document.getElementById('chat-channel-filter').dispatchEvent(new Event('change'));">
        <span class="dot"></span>
        <span>${channel}</span>
        <span>(${count})</span>
      </div>
    `).join('');
  }

  function exportChatData() {
    const dataStr = JSON.stringify(filteredChat, null, 2);
    const blob = new Blob([dataStr], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `chat-export-${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  // Market Panel
  function renderMarket() {
    const auctionMsgs = chatData.filter(m => m.channel === 'auction');

    // Parse auction messages
    const listings = [];
    const sellers = new Set();
    const items = {};

    auctionMsgs.forEach(msg => {
      const text = msg.text;

      // Extract seller name
      const sellerMatch = text.match(/^(\w+)\s+auctions?,/i);
      const seller = sellerMatch ? sellerMatch[1] : 'Unknown';
      sellers.add(seller);

      // Determine type
      const isWts = /\bwts\b/i.test(text);
      const isWtb = /\bwtb\b/i.test(text);
      const type = isWts ? 'wts' : (isWtb ? 'wtb' : 'other');

      // Extract items (look for [Item Name] brackets)
      const itemMatches = text.match(/\[([^\]]+)\]/g) || [];
      itemMatches.forEach(item => {
        const itemName = item.replace(/[\[\]]/g, '');
        items[itemName] = (items[itemName] || 0) + 1;
      });

      // Extract price
      const priceMatch = text.match(/(\d+(?:\.\d+)?)\s*(?:pp?|gold|silver|s|copper|c|plat)/i);
      const price = priceMatch ? priceMatch[0] : '';

      listings.push({
        type,
        seller,
        text: text.replace(/^\w+\s+auctions?,\s*/i, '').substring(0, 100),
        price,
        time: msg.timestamp,
      });
    });

    // Update summary cards
    els.wtsCount.textContent = listings.filter(l => l.type === 'wts').length;
    els.wtbCount.textContent = listings.filter(l => l.type === 'wtb').length;
    els.uniqueItems.textContent = Object.keys(items).length;
    els.activeSellers.textContent = sellers.size;

    // Render listings table
    els.listingsBody.innerHTML = listings.slice(0, 50).map(l => `
      <tr>
        <td><span class="type-${l.type}">${l.type.toUpperCase()}</span></td>
        <td>${escapeHtml(l.seller)}</td>
        <td>${escapeHtml(l.text)}</td>
        <td>${escapeHtml(l.price)}</td>
        <td>${formatTime(l.time)}</td>
      </tr>
    `).join('');

    // Render popular items
    const sortedItems = Object.entries(items).sort((a, b) => b[1] - a[1]).slice(0, 10);
    els.popularItems.innerHTML = sortedItems.map(([name, count]) => `
      <div class="popular-item">
        <span class="item-name">${escapeHtml(name)}</span>
        <span class="item-count">${count} mentions</span>
      </div>
    `).join('') || '<div class="chat-empty">No items detected</div>';
  }

  function filterMarket() {
    // Re-render with filters
    renderMarket();
  }

  // Guild Panel
  function renderGuild() {
    const guildMsgs = chatData.filter(m => m.channel === 'guild');

    const events = [];
    const levelups = {};

    guildMsgs.forEach(msg => {
      const text = msg.text;

      // Level up
      const levelMatch = text.match(/(\w+)\s+leveled to\s+(\d+)/i);
      if (levelMatch) {
        const player = levelMatch[1];
        const level = parseInt(levelMatch[2]);
        events.push({ type: 'levelup', player, detail: `Level ${level}`, time: msg.timestamp });
        levelups[player] = (levelups[player] || 0) + 1;
        return;
      }

      // Promotion
      const promoMatch = text.match(/(\w+)\s+has been promoted to\s+(\w+)/i);
      if (promoMatch) {
        events.push({ type: 'promotion', player: promoMatch[1], detail: promoMatch[2], time: msg.timestamp });
        return;
      }

      // Join
      const joinMatch = text.match(/(\w+)\s+has joined the guild/i);
      if (joinMatch) {
        events.push({ type: 'join', player: joinMatch[1], detail: 'Joined guild', time: msg.timestamp });
        return;
      }

      // Leave
      const leaveMatch = text.match(/(\w+)\s+has left the guild/i);
      if (leaveMatch) {
        events.push({ type: 'leave', player: leaveMatch[1], detail: 'Left guild', time: msg.timestamp });
        return;
      }

      // Kick
      const kickMatch = text.match(/(\w+)\s+has been kicked/i);
      if (kickMatch) {
        events.push({ type: 'kick', player: kickMatch[1], detail: 'Kicked', time: msg.timestamp });
        return;
      }
    });

    // Update summary cards
    els.totalLevelups.textContent = events.filter(e => e.type === 'levelup').length;
    els.totalPromotions.textContent = events.filter(e => e.type === 'promotion').length;
    els.totalJoins.textContent = events.filter(e => e.type === 'join').length;
    els.totalLeaves.textContent = events.filter(e => e.type === 'leave' || e.type === 'kick').length;

    // Render timeline
    const icons = {
      levelup: '↑',
      promotion: '★',
      join: '+',
      leave: '−',
      kick: '×',
    };

    els.guildTimeline.innerHTML = events.slice(0, 30).map(e => `
      <div class="timeline-event">
        <div class="event-icon ${e.type}">${icons[e.type] || '•'}</div>
        <div class="event-content">
          <div class="event-title">${escapeHtml(e.player)}</div>
          <div class="event-detail">${escapeHtml(e.detail)}</div>
        </div>
        <span class="chat-time">${formatTime(e.time)}</span>
      </div>
    `).join('') || '<div class="chat-empty">No guild events</div>';

    // Render leaderboard
    const sortedLeaders = Object.entries(levelups).sort((a, b) => b[1] - a[1]).slice(0, 10);
    els.levelupLeaders.innerHTML = sortedLeaders.map(([player, count], i) => `
      <div class="leader-item">
        <span class="leader-rank">${i + 1}</span>
        <span class="leader-name">${escapeHtml(player)}</span>
        <span class="leader-score">+${count}</span>
      </div>
    `).join('') || '<div class="chat-empty">No level ups</div>';

    // Render events table
    els.guildEventsBody.innerHTML = events.slice(0, 50).map(e => `
      <tr>
        <td>${escapeHtml(e.player)}</td>
        <td><span class="type-${e.type}">${e.type}</span></td>
        <td>${escapeHtml(e.detail)}</td>
        <td>${formatTime(e.time)}</td>
      </tr>
    `).join('');
  }

  function filterGuild() {
    renderGuild();
  }

  // Combat Panel
  function renderCombat() {
    const combatMsgs = chatData.filter(m => m.channel === 'combat');

    let totalDmg = 0;
    let totalHeal = 0;
    let deaths = 0;
    const damageBy = {};

    const lines = combatMsgs.map(msg => {
      const text = msg.text;
      let type = 'other';

      // Parse damage
      const dmgMatch = text.match(/(\d+)\s+points?\s+of\s+(?:(\w+)\s+)?damage/i);
      if (dmgMatch) {
        type = 'damage';
        const dmg = parseInt(dmgMatch[1]);
        totalDmg += dmg;

        // Extract source
        const sourceMatch = text.match(/^(?:Your\s+)?(\w+(?:'s)?)/);
        if (sourceMatch) {
          const source = sourceMatch[1].replace(/'s$/, '');
          damageBy[source] = (damageBy[source] || 0) + dmg;
        }
      }

      // Parse healing
      const healMatch = text.match(/heals?\s+.*?for\s+(\d+)/i);
      if (healMatch) {
        type = 'heal';
        totalHeal += parseInt(healMatch[1]);
      }

      // Parse deaths
      if (/slain|died|killed/i.test(text)) {
        type = 'death';
        deaths++;
      }

      // Parse spells
      if (/begin casting|casting/i.test(text)) {
        type = 'spell';
      }

      return { text, type, time: msg.timestamp };
    });

    // Update summary cards
    els.totalDamage.textContent = totalDmg.toLocaleString();
    els.totalHealing.textContent = totalHeal.toLocaleString();
    els.combatEvents.textContent = combatMsgs.length;
    els.totalDeaths.textContent = deaths;

    // Render combat log
    els.combatLog.innerHTML = lines.slice(0, 100).map(l => `
      <div class="combat-line ${l.type}">${escapeHtml(l.text)}</div>
    `).join('') || '<div class="chat-empty">No combat data</div>';

    // Render damage breakdown
    const sortedDamage = Object.entries(damageBy).sort((a, b) => b[1] - a[1]).slice(0, 8);
    const maxDmg = sortedDamage[0] ? sortedDamage[0][1] : 1;

    els.damageBreakdown.innerHTML = sortedDamage.map(([source, dmg]) => `
      <div class="breakdown-bar">
        <span class="breakdown-label">${escapeHtml(source)}</span>
        <div class="breakdown-fill">
          <div class="breakdown-fill-inner" style="width: ${(dmg / maxDmg * 100).toFixed(1)}%"></div>
        </div>
        <span class="breakdown-value">${dmg.toLocaleString()}</span>
      </div>
    `).join('') || '<div class="chat-empty">No damage data</div>';
  }

  function filterCombat() {
    renderCombat();
  }

  // Utilities
  function escapeHtml(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;')
              .replace(/</g, '&lt;')
              .replace(/>/g, '&gt;')
              .replace(/"/g, '&quot;');
  }

  function formatTime(timestamp) {
    if (!timestamp) return '';
    try {
      const date = new Date(timestamp);
      return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    } catch {
      return '';
    }
  }

  function debounce(fn, ms) {
    let timeout;
    return function(...args) {
      clearTimeout(timeout);
      timeout = setTimeout(() => fn.apply(this, args), ms);
    };
  }

  // Start
  document.addEventListener('DOMContentLoaded', init);
})();
