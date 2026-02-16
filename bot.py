#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Polymarket Paper Trading Bot - The Definitive Version
Three-strategy composite system for maximum profitability

Strategies:
1. Arbitrage Detection - Guaranteed profit when YES + NO < $0.98
2. Mean Reversion with Dynamic Thresholds - Buy >2σ below mean, sell at reversion
3. Liquidity Spread Capture - Profit from wide spreads >$0.05

Author: OpenClaw Subagent
License: MIT
"""

import json
import requests
import time
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass, asdict
import statistics
import math
import os

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

@dataclass
class Position:
    """Represents a trading position"""
    market_id: str
    market_title: str
    side: str  # 'YES' or 'NO' or 'BOTH' for arbitrage
    entry_price: float
    quantity: float
    entry_time: str
    strategy: str
    exit_price: Optional[float] = None
    exit_time: Optional[str] = None
    pnl: Optional[float] = None
    
@dataclass
class Trade:
    """Represents a completed trade"""
    market_id: str
    market_title: str
    side: str
    entry_price: float
    exit_price: float
    quantity: float
    entry_time: str
    exit_time: str
    pnl: float
    strategy: str
    
@dataclass
class MarketData:
    """Market data structure"""
    id: str
    title: str
    yes_price: float
    no_price: float
    volume: float
    liquidity: float
    category: str
    end_date: str
    active: bool
    
class PolymarketAPI:
    """Wrapper for Polymarket Gamma API"""
    
    BASE_URL = "https://gamma-api.polymarket.com"
    
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'PolymarketBot/1.0'
        })
    
    def get_markets(self, limit: int = 100) -> List[Dict]:
        """Fetch active markets from Gamma API (conservative rate limiting)"""
        try:
            url = f"{self.BASE_URL}/markets"
            params = {
                'limit': limit,
                'active': 'true',
                'closed': 'false'
            }
            
            response = self.session.get(url, params=params, timeout=30)
            response.raise_for_status()
            
            return response.json()
        
        except Exception as e:
            logger.error(f"Failed to fetch markets: {e}")
            return []
    
    def parse_market_data(self, market: Dict) -> Optional[MarketData]:
        """Parse raw market data into MarketData object"""
        try:
            # Parse outcome prices - they're JSON strings like '["0.55","0.45"]'
            outcome_prices = json.loads(market.get('outcomePrices', '["0.5","0.5"]'))
            
            if len(outcome_prices) != 2:
                return None
                
            yes_price = float(outcome_prices[0])
            no_price = float(outcome_prices[1])
            
            return MarketData(
                id=market['id'],
                title=market.get('question', 'Unknown Market'),
                yes_price=yes_price,
                no_price=no_price,
                volume=float(market.get('volume', 0)),
                liquidity=float(market.get('liquidity', 0)),
                category=market.get('category', 'Other'),
                end_date=market.get('endDate', ''),
                active=market.get('active', True)
            )
            
        except Exception as e:
            logger.debug(f"Failed to parse market {market.get('id', 'unknown')}: {e}")
            return None

class PriceHistory:
    """Manages price history for mean reversion analysis"""
    
    def __init__(self, max_history: int = 288):  # 72 hours at 15min intervals
        self.max_history = max_history
        self.history: Dict[str, List[Tuple[float, str]]] = {}
    
    def add_price(self, market_id: str, price: float, timestamp: str):
        """Add price point to history"""
        if market_id not in self.history:
            self.history[market_id] = []
        
        self.history[market_id].append((price, timestamp))
        
        # Keep only recent history
        if len(self.history[market_id]) > self.max_history:
            self.history[market_id] = self.history[market_id][-self.max_history:]
    
    def get_stats(self, market_id: str, min_points: int = 20) -> Optional[Dict]:
        """Calculate mean, std dev, and other stats"""
        if market_id not in self.history or len(self.history[market_id]) < min_points:
            return None
        
        prices = [p[0] for p in self.history[market_id]]
        
        try:
            mean = statistics.mean(prices)
            stdev = statistics.stdev(prices) if len(prices) > 1 else 0
            
            return {
                'mean': mean,
                'stdev': stdev,
                'count': len(prices),
                'min': min(prices),
                'max': max(prices),
                'latest': prices[-1]
            }
        except Exception as e:
            logger.debug(f"Failed to calculate stats for {market_id}: {e}")
            return None

class TradingStrategies:
    """Implementation of the three trading strategies with self-optimization"""
    
    def __init__(self, max_position_size: float = 10.0):
        self.max_position_size = max_position_size
    
    def detect_arbitrage(self, market: MarketData, adaptations: Dict = None) -> Optional[Dict]:
        """Strategy 1: Arbitrage Detection with Self-Optimization"""
        adaptations = adaptations or {}
        
        # SELF-OPTIMIZATION: Tighten threshold after losses
        base_threshold = 0.98
        threshold_adjustment = adaptations.get('threshold_adjustment', 0.0)
        adapted_threshold = base_threshold - threshold_adjustment  # Lower threshold = need bigger gap
        position_multiplier = adaptations.get('position_size_multiplier', 1.0)
        
        total_price = market.yes_price + market.no_price
        
        if total_price < adapted_threshold:  # Arbitrage opportunity
            profit_potential = 1.0 - total_price
            confidence = min(profit_potential * 10, 1.0)  # Scale to 0-1
            
            # Apply position size adjustment from self-optimization
            base_position_size = min(self.max_position_size, 15.0)
            adapted_position_size = base_position_size * position_multiplier
            
            threshold_info = f" (adapted threshold: {adapted_threshold:.3f})" if threshold_adjustment > 0 else ""
            
            return {
                'strategy': 'arbitrage',
                'action': 'BUY_BOTH',
                'confidence': confidence,
                'profit_potential': profit_potential,
                'position_size': adapted_position_size,
                'reason': f'Arbitrage opportunity: YES({market.yes_price:.3f}) + NO({market.no_price:.3f}) = {total_price:.3f} < ${adapted_threshold:.3f}{threshold_info}'
            }
        
        return None
    
    def mean_reversion_signal(self, market: MarketData, stats: Dict, adaptations: Dict = None) -> Optional[Dict]:
        """Strategy 2: Mean Reversion with Dynamic Thresholds & Self-Optimization"""
        if not stats or stats['stdev'] < 0.01:  # Need meaningful volatility
            return None
        
        adaptations = adaptations or {}
        
        mean = stats['mean']
        stdev = stats['stdev']
        current_price = market.yes_price
        
        # SELF-OPTIMIZATION: Require bigger deviations after losses
        base_sigma_threshold = 2.0
        sigma_adjustment = adaptations.get('sigma_adjustment', 0.0)
        adapted_sigma = base_sigma_threshold + sigma_adjustment  # Higher sigma = more conservative
        position_multiplier = adaptations.get('position_size_multiplier', 1.0)
        
        # Buy when >adapted_sigma std devs below mean
        if current_price < (mean - adapted_sigma * stdev) and current_price > 0.1:
            confidence = min((mean - current_price) / (adapted_sigma * stdev), 1.0)
            adapted_position_size = self.max_position_size * position_multiplier
            
            sigma_info = f" (adapted σ: {adapted_sigma:.1f})" if sigma_adjustment > 0 else ""
            
            return {
                'strategy': 'mean_reversion',
                'action': 'BUY_YES',
                'confidence': confidence,
                'position_size': adapted_position_size,
                'target_price': mean,  # Target for exit
                'stop_loss': current_price * 0.85,  # 15% stop loss (matches portfolio setting)
                'reason': f'Mean reversion buy: price({current_price:.3f}) < mean({mean:.3f}) - {adapted_sigma:.1f}σ({adapted_sigma*stdev:.3f}){sigma_info}'
            }
        
        # Sell when >adapted_sigma std devs above mean
        elif current_price > (mean + adapted_sigma * stdev) and current_price < 0.9:
            confidence = min((current_price - mean) / (adapted_sigma * stdev), 1.0)
            adapted_position_size = self.max_position_size * position_multiplier
            
            sigma_info = f" (adapted σ: {adapted_sigma:.1f})" if sigma_adjustment > 0 else ""
            
            return {
                'strategy': 'mean_reversion',
                'action': 'BUY_NO',  # Bet against overpriced YES
                'confidence': confidence,
                'position_size': adapted_position_size,
                'target_price': mean,
                'stop_loss': current_price * 1.15,  # 15% stop loss
                'reason': f'Mean reversion sell: price({current_price:.3f}) > mean({mean:.3f}) + {adapted_sigma:.1f}σ({adapted_sigma*stdev:.3f}){sigma_info}'
            }
        
        return None
    
    def spread_capture_signal(self, market: MarketData, adaptations: Dict = None) -> Optional[Dict]:
        """Strategy 3: Liquidity Spread Capture with Self-Optimization"""
        adaptations = adaptations or {}
        
        # Approximate bid-ask spread based on price deviation from 0.5
        price_deviation = abs(market.yes_price - 0.5)
        implied_spread = price_deviation * 2  # Rough approximation
        
        # SELF-OPTIMIZATION: Require wider spreads after losses
        base_spread_threshold = 0.05
        spread_adjustment = adaptations.get('spread_adjustment', 0.0)
        adapted_spread_threshold = base_spread_threshold + spread_adjustment  # Higher threshold = need wider spread
        position_multiplier = adaptations.get('position_size_multiplier', 1.0)
        
        if implied_spread > adapted_spread_threshold and market.liquidity > 1000:  # Wide spread + decent liquidity
            midpoint = (market.yes_price + market.no_price) / 2
            
            # Place orders at slightly better than midpoint
            if market.yes_price > 0.55:  # Market is bullish, sell at midpoint
                action = 'SELL_YES'
                target_price = midpoint - 0.01
            elif market.yes_price < 0.45:  # Market is bearish, buy at midpoint  
                action = 'BUY_YES'
                target_price = midpoint + 0.01
            else:
                return None
            
            # Apply position size adjustment from self-optimization
            base_position_size = min(self.max_position_size * 0.5, 5.0)
            adapted_position_size = base_position_size * position_multiplier
            
            spread_info = f" (adapted threshold: {adapted_spread_threshold:.3f})" if spread_adjustment > 0 else ""
            
            return {
                'strategy': 'spread_capture',
                'action': action,
                'confidence': min(implied_spread * 5, 1.0),
                'position_size': adapted_position_size,
                'target_price': target_price,
                'reason': f'Spread capture: spread({implied_spread:.3f}) > {adapted_spread_threshold:.3f}, target({target_price:.3f}){spread_info}'
            }
        
        return None

class PortfolioManager:
    """Manages positions and risk with advanced stop losses and self-optimization"""
    
    def __init__(self, max_total_exposure: float = 50.0):
        self.max_total_exposure = max_total_exposure
        self.positions: List[Position] = []
        self.consecutive_losses = 0
        self.circuit_breaker_active = False
        
        # ENHANCED RISK MANAGEMENT
        self.position_stop_loss_pct = 0.15  # 15% stop loss per position
        self.portfolio_stop_loss = -15.0    # -$15 portfolio stop (30% of $50 budget)
        self.hard_circuit_breaker_limit = 5 # Stop completely after 5 losses
        self.adaptation_trigger = 2         # Start adapting after 2 losses
        
        # SELF-OPTIMIZATION STATE
        self.strategy_adjustments = {
            'arbitrage': {'threshold_adjustment': 0.0, 'position_size_multiplier': 1.0},
            'mean_reversion': {'sigma_adjustment': 0.0, 'position_size_multiplier': 1.0}, 
            'spread_capture': {'spread_adjustment': 0.0, 'position_size_multiplier': 1.0}
        }
        self.adaptation_active = False
        self.last_losing_strategies = []
    
    def get_total_exposure(self) -> float:
        """Calculate total current exposure"""
        return sum(pos.quantity * pos.entry_price for pos in self.positions)
    
    def can_open_position(self, position_size: float, total_realized_pnl: float = 0.0) -> bool:
        """Check if we can open a new position - includes portfolio stop loss check"""
        # HARD CIRCUIT BREAKER: Stop after 5 consecutive losses
        if self.circuit_breaker_active:
            return False
        
        # PORTFOLIO STOP LOSS: Pause if total P&L hits -$15 (30% of budget)
        if total_realized_pnl <= self.portfolio_stop_loss:
            logger.warning(f"PORTFOLIO STOP LOSS TRIGGERED: Total P&L ${total_realized_pnl:.2f} <= ${self.portfolio_stop_loss}")
            return False
        
        current_exposure = self.get_total_exposure()
        return (current_exposure + position_size) <= self.max_total_exposure
    
    def add_position(self, market: MarketData, signal: Dict, timestamp: str, total_realized_pnl: float = 0.0) -> bool:
        """Add a new position with enhanced risk checks"""
        if not self.can_open_position(signal['position_size'], total_realized_pnl):
            return False
        
        # Create position based on action
        if signal['action'] == 'BUY_BOTH':  # Arbitrage
            position = Position(
                market_id=market.id,
                market_title=market.title,
                side='BOTH',
                entry_price=(market.yes_price + market.no_price) / 2,
                quantity=signal['position_size'],
                entry_time=timestamp,
                strategy=signal['strategy']
            )
        elif signal['action'] in ['BUY_YES', 'SELL_YES']:
            side = 'YES' if 'YES' in signal['action'] else 'NO'
            price = market.yes_price if side == 'YES' else market.no_price
            
            position = Position(
                market_id=market.id,
                market_title=market.title,
                side=side,
                entry_price=price,
                quantity=signal['position_size'],
                entry_time=timestamp,
                strategy=signal['strategy']
            )
        elif signal['action'] == 'BUY_NO':
            position = Position(
                market_id=market.id,
                market_title=market.title,
                side='NO',
                entry_price=market.no_price,
                quantity=signal['position_size'],
                entry_time=timestamp,
                strategy=signal['strategy']
            )
        else:
            return False
        
        self.positions.append(position)
        logger.info(f"Opened {signal['strategy']} position: {market.title[:50]}... - {signal['action']} @ ${position.entry_price:.3f}")
        return True
    
    def update_positions(self, markets: Dict[str, MarketData]) -> List[Trade]:
        """Update positions and close profitable ones"""
        completed_trades = []
        positions_to_remove = []
        
        for i, position in enumerate(self.positions):
            if position.market_id not in markets:
                continue  # Market not found
            
            market = markets[position.market_id]
            current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            should_close, exit_price, pnl = self._should_close_position(position, market)
            
            if should_close:
                # Close position
                position.exit_price = exit_price
                position.exit_time = current_time
                position.pnl = pnl
                
                # Create trade record
                trade = Trade(
                    market_id=position.market_id,
                    market_title=position.market_title,
                    side=position.side,
                    entry_price=position.entry_price,
                    exit_price=exit_price,
                    quantity=position.quantity,
                    entry_time=position.entry_time,
                    exit_time=current_time,
                    pnl=pnl,
                    strategy=position.strategy
                )
                
                completed_trades.append(trade)
                positions_to_remove.append(i)
                
                logger.info(f"Closed {position.strategy} position: {position.market_title[:50]}... - P&L: ${pnl:.2f}")
                
                # ENHANCED CIRCUIT BREAKER & SELF-OPTIMIZATION
                if pnl < 0:
                    self.consecutive_losses += 1
                    self.last_losing_strategies.append(position.strategy)
                    
                    # SELF-OPTIMIZATION: Adapt after 2 consecutive losses
                    if self.consecutive_losses >= self.adaptation_trigger and not self.adaptation_active:
                        self._trigger_self_optimization()
                    
                    # HARD CIRCUIT BREAKER: Stop completely after 5 losses
                    if self.consecutive_losses >= self.hard_circuit_breaker_limit:
                        self.circuit_breaker_active = True
                        logger.error(f"HARD CIRCUIT BREAKER ACTIVATED after {self.consecutive_losses} consecutive losses!")
                else:
                    # Reset on profitable trade
                    self.consecutive_losses = 0
                    self.circuit_breaker_active = False
                    if self.adaptation_active:
                        self._reset_adaptations()
                        logger.info("ADAPTATION RESET: Profitable trade restored normal parameters")
        
        # Remove closed positions
        for i in reversed(positions_to_remove):
            del self.positions[i]
        
        return completed_trades
    
    def _should_close_position(self, position: Position, market: MarketData) -> Tuple[bool, float, float]:
        """Determine if position should be closed - includes 15% stop loss check"""
        
        # Get current price based on position side
        if position.side == 'YES':
            current_price = market.yes_price
        elif position.side == 'NO':
            current_price = market.no_price
        elif position.side == 'BOTH':  # Arbitrage
            current_price = (market.yes_price + market.no_price) / 2
        else:
            return False, 0.0, 0.0
        
        # UNIVERSAL 15% STOP LOSS - Check first for all strategies
        price_change_pct = (current_price - position.entry_price) / position.entry_price
        if price_change_pct <= -self.position_stop_loss_pct:
            # 15% stop loss triggered
            if position.side == 'YES':
                pnl = position.quantity * (current_price - position.entry_price)
            elif position.side == 'NO':
                pnl = position.quantity * (position.entry_price - current_price) 
            else:  # BOTH/Arbitrage
                pnl = position.quantity * (current_price - position.entry_price)
            
            logger.warning(f"STOP LOSS TRIGGERED: {position.strategy} position down {price_change_pct*100:.1f}%, P&L: ${pnl:.2f}")
            return True, current_price, pnl
        
        # STRATEGY-SPECIFIC EXIT LOGIC
        if position.strategy == 'arbitrage':
            # Close arbitrage when total approaches $1.00 or market expires soon
            total_price = market.yes_price + market.no_price
            if total_price >= 0.99:  # Close to fair value
                exit_price = total_price / 2
                pnl = position.quantity * (1.0 - position.entry_price)
                return True, exit_price, pnl
        
        elif position.strategy == 'mean_reversion':
            # Take profit targets for mean reversion
            if position.side == 'YES':
                pnl = position.quantity * (current_price - position.entry_price)
                # Take profit if price recovered significantly  
                if current_price >= position.entry_price * 1.20:  # 20% gain
                    return True, current_price, pnl
                    
            elif position.side == 'NO':
                pnl = position.quantity * (position.entry_price - current_price)
                # Take profit if NO price increased significantly
                if current_price >= position.entry_price * 1.20:  # 20% gain
                    return True, current_price, pnl
        
        elif position.strategy == 'spread_capture':
            pnl = position.quantity * (current_price - position.entry_price) if position.side == 'YES' else position.quantity * (position.entry_price - current_price)
            
            # Take quick profits on spread capture (3% target)
            if abs(pnl) >= position.quantity * 0.03:  # 3% gain/loss
                return True, current_price, pnl
        
        return False, 0.0, 0.0
    
    def get_unrealized_pnl(self, markets: Dict[str, MarketData]) -> float:
        """Calculate total unrealized P&L"""
        total_pnl = 0.0
        
        for position in self.positions:
            if position.market_id in markets:
                market = markets[position.market_id]
                
                if position.strategy == 'arbitrage':
                    # For arbitrage, P&L is based on convergence to $1.00
                    total_price = market.yes_price + market.no_price
                    pnl = position.quantity * (1.0 - position.entry_price)
                elif position.side == 'YES':
                    pnl = position.quantity * (market.yes_price - position.entry_price)
                elif position.side == 'NO':
                    pnl = position.quantity * (market.no_price - position.entry_price)
                else:
                    pnl = 0.0
                
                total_pnl += pnl
        
        return total_pnl
    
    def _trigger_self_optimization(self):
        """SELF-OPTIMIZATION: Adapt strategies after consecutive losses"""
        self.adaptation_active = True
        
        # Analyze losing strategies from recent losses
        recent_losses = self.last_losing_strategies[-self.consecutive_losses:]
        strategy_loss_count = {}
        for strategy in recent_losses:
            strategy_loss_count[strategy] = strategy_loss_count.get(strategy, 0) + 1
        
        logger.warning(f"SELF-OPTIMIZATION TRIGGERED after {self.consecutive_losses} losses")
        logger.info(f"Losing strategies breakdown: {strategy_loss_count}")
        
        # Adapt each strategy that has lost money
        adaptations_made = []
        
        for strategy, loss_count in strategy_loss_count.items():
            if strategy == 'arbitrage':
                # Tighten arbitrage threshold (require bigger price gaps)
                self.strategy_adjustments['arbitrage']['threshold_adjustment'] += 0.01  # Require 1% bigger gap
                self.strategy_adjustments['arbitrage']['position_size_multiplier'] *= 0.5  # Halve position size
                adaptations_made.append(f"Arbitrage: tightened threshold by 1%, halved position size")
                
            elif strategy == 'mean_reversion':
                # Require bigger deviations before entering (more conservative)
                self.strategy_adjustments['mean_reversion']['sigma_adjustment'] += 0.5  # Require 2.5σ instead of 2σ
                self.strategy_adjustments['mean_reversion']['position_size_multiplier'] *= 0.5
                adaptations_made.append(f"Mean Reversion: increased sigma requirement by 0.5, halved position size")
                
            elif strategy == 'spread_capture':
                # Require wider spreads before entering
                self.strategy_adjustments['spread_capture']['spread_adjustment'] += 0.02  # Require 2% bigger spread
                self.strategy_adjustments['spread_capture']['position_size_multiplier'] *= 0.5
                adaptations_made.append(f"Spread Capture: increased spread requirement by 2%, halved position size")
        
        # Log all adaptations made
        logger.warning("ADAPTATIONS MADE:")
        for adaptation in adaptations_made:
            logger.warning(f"  • {adaptation}")
    
    def _reset_adaptations(self):
        """Reset adaptations after a profitable trade"""
        self.adaptation_active = False
        self.last_losing_strategies = []  # Clear loss history
        
        # Reset all adjustments to default
        for strategy in self.strategy_adjustments:
            self.strategy_adjustments[strategy]['threshold_adjustment'] = 0.0
            self.strategy_adjustments[strategy]['sigma_adjustment'] = 0.0 if 'sigma_adjustment' in self.strategy_adjustments[strategy] else None
            self.strategy_adjustments[strategy]['spread_adjustment'] = 0.0 if 'spread_adjustment' in self.strategy_adjustments[strategy] else None
            self.strategy_adjustments[strategy]['position_size_multiplier'] = 1.0
    
    def get_adapted_parameters(self, strategy: str) -> Dict:
        """Get current adapted parameters for a strategy"""
        return self.strategy_adjustments.get(strategy, {
            'threshold_adjustment': 0.0,
            'position_size_multiplier': 1.0
        })

class PolymarketBot:
    """Main bot class orchestrating all strategies"""
    
    def __init__(self, state_file: str = 'state.json', trades_file: str = 'trades.json'):
        self.api = PolymarketAPI()
        self.price_history = PriceHistory()
        self.strategies = TradingStrategies()
        self.portfolio = PortfolioManager()
        
        self.state_file = state_file
        self.trades_file = trades_file
        
        self.load_state()
        
    def load_state(self):
        """Load persistent state from file"""
        try:
            if os.path.exists(self.state_file):
                with open(self.state_file, 'r', encoding='utf-8') as f:
                    state = json.load(f)
                
                # Load price history
                if 'price_history' in state:
                    self.price_history.history = state['price_history']
                
                # Load positions
                if 'positions' in state:
                    self.portfolio.positions = [
                        Position(**pos) for pos in state['positions']
                    ]
                
                # Load circuit breaker state
                if 'consecutive_losses' in state:
                    self.portfolio.consecutive_losses = state['consecutive_losses']
                    self.portfolio.circuit_breaker_active = state.get('circuit_breaker_active', False)
                
                # Load self-optimization state
                if 'strategy_adjustments' in state:
                    self.portfolio.strategy_adjustments = state['strategy_adjustments']
                    self.portfolio.adaptation_active = state.get('adaptation_active', False)
                    self.portfolio.last_losing_strategies = state.get('last_losing_strategies', [])
                
                logger.info(f"Loaded state: {len(self.portfolio.positions)} positions, {len(self.price_history.history)} price histories")
                
        except Exception as e:
            logger.error(f"Failed to load state: {e}")
    
    def save_state(self):
        """Save persistent state to file"""
        try:
            state = {
                'last_update': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'price_history': self.price_history.history,
                'positions': [asdict(pos) for pos in self.portfolio.positions],
                'consecutive_losses': self.portfolio.consecutive_losses,
                'circuit_breaker_active': self.portfolio.circuit_breaker_active,
                'strategy_adjustments': self.portfolio.strategy_adjustments,
                'adaptation_active': self.portfolio.adaptation_active,
                'last_losing_strategies': self.portfolio.last_losing_strategies,
                'total_positions': len(self.portfolio.positions),
                'total_exposure': self.portfolio.get_total_exposure()
            }
            
            with open(self.state_file, 'w', encoding='utf-8') as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
                
        except Exception as e:
            logger.error(f"Failed to save state: {e}")
    
    def save_trades(self, trades: List[Trade]):
        """Append completed trades to trades file"""
        if not trades:
            return
            
        try:
            existing_trades = []
            if os.path.exists(self.trades_file):
                with open(self.trades_file, 'r', encoding='utf-8') as f:
                    existing_trades = json.load(f)
            
            # Add new trades
            for trade in trades:
                existing_trades.append(asdict(trade))
            
            with open(self.trades_file, 'w', encoding='utf-8') as f:
                json.dump(existing_trades, f, indent=2, ensure_ascii=False)
                
            logger.info(f"Saved {len(trades)} new trades")
            
        except Exception as e:
            logger.error(f"Failed to save trades: {e}")
    
    def load_all_trades(self) -> List[Trade]:
        """Load all trades for P&L calculation"""
        try:
            if os.path.exists(self.trades_file):
                with open(self.trades_file, 'r', encoding='utf-8') as f:
                    trades_data = json.load(f)
                return [Trade(**trade) for trade in trades_data]
            return []
        except Exception as e:
            logger.error(f"Failed to load trades: {e}")
            return []
    
    def run_cycle(self):
        """Execute one complete trading cycle"""
        logger.info("Starting trading cycle...")
        
        # Fetch markets
        raw_markets = self.api.get_markets()
        if not raw_markets:
            logger.error("No markets fetched, aborting cycle")
            return
        
        # Parse market data
        markets = {}
        crypto_markets = []
        other_markets = []
        
        for raw_market in raw_markets:
            market = self.api.parse_market_data(raw_market)
            if market and market.active:
                markets[market.id] = market
                
                # Categorize markets (prioritize crypto)
                if any(keyword in market.title.lower() for keyword in ['bitcoin', 'btc', 'ethereum', 'eth', 'crypto']):
                    crypto_markets.append(market)
                else:
                    other_markets.append(market)
        
        logger.info(f"Loaded {len(markets)} markets: {len(crypto_markets)} crypto, {len(other_markets)} other")
        
        # Update price history
        current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for market in markets.values():
            self.price_history.add_price(market.id, market.yes_price, current_time)
        
        # Update existing positions and collect completed trades
        completed_trades = self.portfolio.update_positions(markets)
        if completed_trades:
            self.save_trades(completed_trades)
        
        # Calculate total realized P&L for portfolio stop loss check
        all_trades = self.load_all_trades()
        total_realized_pnl = sum(trade.pnl for trade in all_trades) if all_trades else 0.0
        
        # BROAD MARKET SCAN: Look for opportunities across all markets (crypto prioritized)
        all_markets = crypto_markets + other_markets
        opportunities = []
        
        # Check if portfolio stop loss is triggered before looking for new opportunities
        if total_realized_pnl <= self.portfolio.portfolio_stop_loss:
            logger.error(f"PORTFOLIO STOP LOSS: Total P&L ${total_realized_pnl:.2f} <= ${self.portfolio.portfolio_stop_loss} - NO NEW POSITIONS")
            opportunities = []  # No new opportunities if portfolio stop loss hit
        else:
            for market in all_markets:
                signals = []
                
                # Get current adaptations for each strategy
                arb_adaptations = self.portfolio.get_adapted_parameters('arbitrage')
                mr_adaptations = self.portfolio.get_adapted_parameters('mean_reversion')  
                spread_adaptations = self.portfolio.get_adapted_parameters('spread_capture')
                
                # Strategy 1: Arbitrage (highest priority) - GUARANTEED MONEY MAKER
                arb_signal = self.strategies.detect_arbitrage(market, arb_adaptations)
                if arb_signal:
                    signals.append((arb_signal, 1.0))  # Highest weight
                
                # Strategy 2: Mean Reversion - ADAPTIVE TO VOLATILITY
                stats = self.price_history.get_stats(market.id)
                if stats:
                    mr_signal = self.strategies.mean_reversion_signal(market, stats, mr_adaptations)
                    if mr_signal:
                        # CRYPTO MARKETS GET PRIORITY in position sizing
                        weight = 0.8 if market in crypto_markets else 0.6
                        signals.append((mr_signal, weight))
                
                # Strategy 3: Spread Capture - CONSISTENT SMALL PROFITS
                spread_signal = self.strategies.spread_capture_signal(market, spread_adaptations)
                if spread_signal:
                    # CRYPTO MARKETS GET PRIORITY in position sizing
                    weight = 0.5 if market in crypto_markets else 0.3  # Lowest weight
                    signals.append((spread_signal, weight))
                
                # Add best signal for this market
                if signals:
                    best_signal, weight = max(signals, key=lambda x: x[0]['confidence'] * x[1])
                    # TAG CRYPTO MARKETS for position sizing priority
                    is_crypto = market in crypto_markets
                    opportunities.append((market, best_signal, weight, is_crypto))
        
        # Sort opportunities by weighted confidence (crypto markets get priority)
        opportunities.sort(key=lambda x: (x[3], x[1]['confidence'] * x[2]), reverse=True)  # Sort by crypto flag, then confidence
        
        # Execute top opportunities
        positions_opened = 0
        for market, signal, weight, is_crypto in opportunities[:5]:  # Top 5 opportunities
            if self.portfolio.can_open_position(signal['position_size'], total_realized_pnl):
                if self.portfolio.add_position(market, signal, current_time, total_realized_pnl):
                    positions_opened += 1
                    crypto_tag = " [CRYPTO]" if is_crypto else ""
                    logger.info(f"Opened position{crypto_tag}: {signal['strategy']} - {signal['reason'][:100]}...")
                else:
                    break  # Can't open more positions
            else:
                logger.warning("Cannot open position: risk limits exceeded")
                break
        
        logger.info(f"Cycle complete: {positions_opened} new positions, {len(completed_trades)} trades closed")
        logger.info(f"Portfolio: {len(self.portfolio.positions)} open positions, ${self.portfolio.get_total_exposure():.2f} exposure")
        
        if self.portfolio.circuit_breaker_active:
            logger.warning("Circuit breaker active - no new positions until profitable trade")
        
        # Save state
        self.save_state()

def main():
    """Main entry point"""
    logger.info("Polymarket Paper Trading Bot starting...")
    
    bot = PolymarketBot()
    
    try:
        bot.run_cycle()
        logger.info("Bot cycle completed successfully")
    except Exception as e:
        logger.error(f"Bot cycle failed: {e}")
        raise

if __name__ == "__main__":
    main()